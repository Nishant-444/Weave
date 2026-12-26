import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sse_starlette.sse import EventSourceResponse

from app.core.auth import Caller, CallerFirstRoute, current_caller
from app.core.config import get_settings
from app.core.database import db
from app.core.ownership import get_collection
from app.core.usage import LimitReached, counting_for
from app.models.document import UploadResponse
from app.services.ingest_queue import ingest_queue
from app.services.job_manager import job_manager
from app.services.ingest_pipeline import process_pdf_document
from app.services.csv_ingest_pipeline import process_csv_document

logger = logging.getLogger("uvicorn.error")
router = APIRouter(tags=["ingest"], route_class=CallerFirstRoute)

READ_SIZE = 1024 * 1024


async def read_limited(file: UploadFile) -> bytes:
    """Read an upload in pieces, and stop as soon as it is over the size limit."""
    limit_mb = get_settings().max_upload_mb
    content = bytearray()
    while piece := await file.read(READ_SIZE):
        content += piece
        if len(content) > limit_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"The file is too large. The limit is {limit_mb} MB.")
    return bytes(content)


async def add_document(conn, owner_id: str, collection_id: UUID, filename: str, doc_type: str, file_size: int) -> UUID:
    """Add a document that is being processed, unless its owner has too many. Needs a transaction."""
    limit = get_settings().documents_per_user
    if limit:
        # Two uploads of one person wait for each other here, so that both are counted
        await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 0));", owner_id)
        count = await conn.fetchval(
            "SELECT COUNT(*) FROM documents d JOIN collections c ON c.id = d.collection_id WHERE c.owner_id = $1;",
            owner_id,
        )
        if count >= limit:
            raise LimitReached(
                "documents", f"You have reached the limit of {limit} documents. Delete one to add another.")
    row = await conn.fetchrow(
        """
        INSERT INTO documents (collection_id, filename, type, status, file_size)
        VALUES ($1, $2, $3, 'processing', $4)
        RETURNING id;
        """,
        collection_id, filename, doc_type, file_size,
    )
    return row["id"]


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED, summary="Upload PDF or CSV document for ingestion")
async def upload_document(
    file: UploadFile = File(..., description="PDF or CSV file to ingest"),
    collection_id: str = Form(..., description="Collection UUID"),
    caller: Caller = Depends(current_caller),
) -> UploadResponse:
    """
    Upload a PDF or CSV document.
    - PDF: Extracted per-page, chunked, and embedded into pgvector.
    - CSV (Dual Path): Loaded into a typed PostgreSQL table for SQL aggregations AND row-serialized into pgvector chunks.
    Files are processed one at a time in the background. Returns a job_id for live SSE tracking.
    """
    target_col_id = (await get_collection(collection_id, caller))["id"]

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
        file_bytes = await read_limited(file)
        if not file_bytes:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Uploaded file is empty.",
            )

        # 3. Create document record in PostgreSQL
        async with db.transaction() as conn:
            document_id = await add_document(
                conn, caller.owner_id, target_col_id, filename, doc_type, len(file_bytes))
        doc_id_str = str(document_id)
        col_id_str = str(target_col_id)

        # 4. Process the file when the ones before it are finished
        job_id = job_manager.create_job(document_id=doc_id_str, owner_id=caller.owner_id)
        process = process_pdf_document if is_pdf else process_csv_document

        async def job() -> None:
            with counting_for(caller):
                await process(doc_id_str, col_id_str, filename, file_bytes, job_id)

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
