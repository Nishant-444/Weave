"""Processes uploads one at a time, because the server has little memory and waiting files are held in it."""
import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from app.core.database import db
from app.core.usage import RETURN_GUEST_UPLOAD_SQL, LimitReached
from app.services.job_manager import job_manager

logger = logging.getLogger("uvicorn.error")

MAX_WAITING = 5
UNEXPECTED_ERROR = "This file could not be processed."
RESTART_ERROR = "The server restarted. Please upload the file again."

Job = Callable[[], Awaitable[None]]


class IngestError(ValueError):
    """The file cannot be processed. The text is shown to people, so it must not contain technical details."""


@dataclass(frozen=True)
class IngestLimits:
    """Limits for one file. None means no limit."""
    max_pages: Optional[int] = None
    max_rows: Optional[int] = None


class IngestQueue:
    def __init__(self) -> None:
        self.waiting: deque[Job] = deque()
        self.reserved = 0
        self.worker: Optional[asyncio.Task] = None

    def check_room(self) -> None:
        if len(self.waiting) + self.reserved >= MAX_WAITING:
            raise LimitReached("busy", "Weave is busy. Please try again in a few minutes.")

    @contextmanager
    def reserve(self) -> Iterator[None]:
        """Keep a place while the document is created, so that no document is left behind without one."""
        self.check_room()
        self.reserved += 1
        try:
            yield
        finally:
            self.reserved -= 1

    def submit(self, job: Job) -> None:
        """Process a file when the ones before it are finished."""
        if len(self.waiting) >= MAX_WAITING:
            raise LimitReached("busy", "Weave is busy. Please try again in a few minutes.")
        self.waiting.append(job)
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self._work())

    async def _work(self) -> None:
        while self.waiting:
            job = self.waiting.popleft()
            try:
                await job()
            except Exception as e:
                logger.error(f"Error in an upload job: {e!r}", exc_info=True)


ingest_queue = IngestQueue()


async def insert_document(conn, collection_id: UUID, filename: str, doc_type: str, file_size: int) -> UUID:
    row = await conn.fetchrow(
        """
        INSERT INTO documents (collection_id, filename, type, status, file_size)
        VALUES ($1, $2, $3, 'processing', $4)
        RETURNING id;
        """,
        collection_id, filename, doc_type, file_size,
    )
    return row["id"]


async def mark_failed(document_id: UUID, message: str) -> None:
    """Also delete what was saved, because search and SQL do not check the status."""
    async with db.transaction() as conn:
        # A deletion of the collection at the same moment waits for this, or this waits for it
        await conn.execute(
            "SELECT 1 FROM collections WHERE id = (SELECT collection_id FROM documents WHERE id = $1) "
            "FOR NO KEY UPDATE;", document_id)
        # Also when it is not in csv_tables, or nothing would ever find this table
        await conn.execute(f'DROP TABLE IF EXISTS "csv_doc_{document_id.hex}";')
        for table in ("csv_tables", "chunks", "document_pages", "insights"):
            await conn.execute(f"DELETE FROM {table} WHERE document_id = $1;", document_id)
        await conn.execute(RETURN_GUEST_UPLOAD_SQL, document_id)
        await conn.execute("UPDATE documents SET status = 'failed', error = $1 WHERE id = $2;", message, document_id)


async def fail_document(document_id: str, job_id: str, error: Exception) -> None:
    """Log what went wrong, and show people only errors that Weave wrote for them."""
    logger.error(f"Error ingesting document {document_id}: {error!r}", exc_info=error)
    message = str(error) if isinstance(error, IngestError) else UNEXPECTED_ERROR
    try:
        await mark_failed(UUID(document_id), message)
    except Exception as e:
        logger.error(f"Could not mark document {document_id} as failed: {e!r}")
    await job_manager.emit_event(job_id=job_id, stage="failed", progress_percent=100, message=message, error=message)


async def fail_interrupted_documents() -> int:
    """Mark the documents that a restart left unfinished. Run this before any upload is accepted."""
    documents = await db.fetch_all("SELECT id FROM documents WHERE status = 'processing';")
    count = 0
    for document in documents:
        try:
            await mark_failed(document["id"], RESTART_ERROR)
            count += 1
        except Exception as e:
            logger.error(f"Could not mark interrupted document {document['id']} as failed: {e!r}")
    return count
