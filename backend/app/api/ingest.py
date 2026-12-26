import logging
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sse_starlette.sse import EventSourceResponse

from app.core.auth import Caller, CallerFirstRoute, current_caller
from app.core.config import get_settings
from app.core.database import db
from app.core.ownership import get_collection
from app.core.usage import LimitReached, check_guest_upload, claim_guest_upload, claim_upload, counting_for
from app.models.document import UploadResponse
from app.services.ingest_queue import IngestLimits, ingest_queue, insert_document
from app.services.job_manager import job_manager
from app.services.ingest_pipeline import process_pdf_document
from app.services.csv_ingest_pipeline import process_csv_document

logger = logging.getLogger("uvicorn.error")

MB = 1024 * 1024
READ_SIZE = MB
GUEST_UPLOAD_MB = 5
GUEST_LIMITS = IngestLimits(max_pages=50, max_rows=5000)

RENAME_CHAT_SQL = "UPDATE collections SET name = $2 WHERE owner_id = $1 RETURNING id;"
CREATE_CHAT_SQL = "INSERT INTO collections (owner_id, name) VALUES ($1, $2) RETURNING id;"


def upload_limit_mb(caller: Caller) -> int:
    limit = get_settings().max_upload_mb
    return min(limit, GUEST_UPLOAD_MB) if caller.is_guest else limit


def too_large(limit_mb: int) -> HTTPException:
    return HTTPException(status_code=413, detail=f"The file is too large. The limit is {limit_mb} MB.")


class UploadRoute(CallerFirstRoute):
    async def before_body(self, request: Request, caller: Caller) -> None:
        """Refuse an upload that cannot succeed before its file is read."""
        if request.method != "POST":
            return
        ingest_queue.check_room()
        if caller.is_guest:
            await check_guest_upload(caller)
            limit_mb = upload_limit_mb(caller)
            size = request.headers.get("content-length", "")
            if size.isdecimal() and int(size) > (limit_mb + 1) * MB:  # the form around the file is far below 1 MB
                raise too_large(limit_mb)


router = APIRouter(tags=["ingest"], route_class=UploadRoute)


async def read_limited(file: UploadFile, limit_mb: int) -> bytes:
    """Read an upload in pieces, and stop as soon as it is over the size limit."""
    content = bytearray()
    while piece := await file.read(READ_SIZE):
        content += piece
        if len(content) > limit_mb * MB:
            raise too_large(limit_mb)
    return bytes(content)


def chat_name(filename: str) -> str:
    """A guest's chat is named after its file, without the .pdf or .csv at the end."""
    return filename[:-4].strip()[:100].strip() or "My file"


async def guest_chat(conn, caller: Caller, filename: str) -> UUID:
    """A guest has one chat. It already exists when an earlier upload failed and was given back."""
    name = chat_name(filename)
    return (
        await conn.fetchval(RENAME_CHAT_SQL, caller.owner_id, name)
        or await conn.fetchval(CREATE_CHAT_SQL, caller.owner_id, name)
    )


async def add_document(conn, caller: Caller, collection_id: UUID, filename: str, doc_type: str, file_size: int) -> UUID:
    """Add a user's document that is being processed, unless they are at a limit. Needs a transaction."""
    limit = get_settings().documents_per_user
    if limit:
        # Two uploads of one person wait for each other here, so that both are counted
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0));", caller.owner_id)
        count = await conn.fetchval(
            "SELECT COUNT(*) FROM documents d JOIN collections c ON c.id = d.collection_id WHERE c.owner_id = $1;",
            caller.owner_id,
        )
        if count >= limit:
            raise LimitReached(
                "documents", f"You have reached the limit of {limit} documents. Delete one to add another.")
    await claim_upload(conn, caller)
    return await insert_document(conn, collection_id, filename, doc_type, file_size)


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED, summary="Upload PDF or CSV document for ingestion")
async def upload_document(
    file: UploadFile = File(..., description="PDF or CSV file to ingest"),
    collection_id: Optional[str] = Form(None, description="Collection UUID. Guests leave it out, and get a new chat."),
    caller: Caller = Depends(current_caller),
) -> UploadResponse:
    """
    Upload a PDF or CSV document.
    - PDF: Extracted per-page, chunked, and embedded into pgvector.
    - CSV (Dual Path): Loaded into a typed PostgreSQL table for SQL aggregations AND row-serialized into pgvector chunks.
    Files are processed one at a time in the background. Returns a job_id for live SSE tracking.
    """
    target_col_id = None
    if collection_id is not None:
        target_col_id = (await get_collection(collection_id, caller, write=True))["id"]
    elif not caller.is_guest:
        raise HTTPException(status_code=422, detail="collection_id is required.")

    # 1. Validate file format
    filename = file.filename or "uploaded_file"
    lower_filename = filename.lower()
    is_pdf = lower_filename.endswith(".pdf")
    is_csv = lower_filename.endswith(".csv")

    if not (is_pdf or is_csv):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file format. Please upload a .pdf or .csv document.",
        )

    doc_type = "pdf" if is_pdf else "csv"

    # 2. Keep a place in the queue before the file is held in memory
    with ingest_queue.reserve():
        file_bytes = await read_limited(file, upload_limit_mb(caller))
        if not file_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty.",
            )

        # 3. Create document record in PostgreSQL
        async with db.transaction() as conn:
            if caller.is_guest:
                await claim_guest_upload(conn, caller)
                target_col_id = target_col_id or await guest_chat(conn, caller, filename)
                document_id = await insert_document(conn, target_col_id, filename, doc_type, len(file_bytes))
            else:
                document_id = await add_document(conn, caller, target_col_id, filename, doc_type, len(file_bytes))
        doc_id_str = str(document_id)
        col_id_str = str(target_col_id)

        # 4. Process the file when the ones before it are finished
        job_id = job_manager.create_job(document_id=doc_id_str, owner_id=caller.owner_id)
        process = process_pdf_document if is_pdf else process_csv_document
        limits = GUEST_LIMITS if caller.is_guest else IngestLimits()

        async def job() -> None:
            with counting_for(caller):
                await process(doc_id_str, col_id_str, filename, file_bytes, job_id, limits)

        ingest_queue.submit(job)

    return UploadResponse(
        document_id=doc_id_str,
        job_id=job_id,
        filename=filename,
        collection_id=col_id_str,
        status="processing",
        message=f"{doc_type.upper()} uploaded successfully. It is processed in the background.",
    )


@router.get("/ingest/progress/{job_id}", summary="Stream ingestion progress via Server-Sent Events (SSE)")
async def stream_ingest_progress(job_id: str, caller: Caller = Depends(current_caller)):
    """
    SSE stream emitting live stage events:
    `parsing` ➔ `chunking`/`storing` ➔ `embedding` ➔ `done` (or `failed`).
    """
    if not job_manager.is_owner(job_id, caller.owner_id):
        raise HTTPException(status_code=404, detail="Ingestion job not found.")

    async def event_generator():
        async for event in job_manager.subscribe(job_id):
            yield {
                "event": "progress",
                "data": event.model_dump_json(),
            }
            if event.stage in ("done", "failed"):
                break

    return EventSourceResponse(event_generator())
