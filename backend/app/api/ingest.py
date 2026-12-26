import asyncio
import json
import logging
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sse_starlette.sse import EventSourceResponse

from app.core.auth import Caller, CallerFirstRoute, current_caller
from app.core.config import get_settings
from app.core.database import db
from app.core.ownership import get_collection
from app.models.document import UploadResponse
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
    Initiates background ingestion pipeline and returns a job_id for live SSE tracking.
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

    # Read file bytes
    file_bytes = await read_limited(file)
    file_size = len(file_bytes)
    if file_size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # 2. Create document record in PostgreSQL
    query = """
    INSERT INTO documents (collection_id, filename, type, status, file_size)
    VALUES ($1, $2, $3, 'processing', $4)
    RETURNING id;
    """
    doc_row = await db.fetch_one(query, target_col_id, filename, doc_type, file_size)
    if not doc_row:
        raise HTTPException(status_code=500, detail="Failed to initialize document record in database.")

    doc_id_str = str(doc_row["id"])
    col_id_str = str(target_col_id)

    # 3. Create background job
    job_id = job_manager.create_job(document_id=doc_id_str, owner_id=caller.owner_id)

    # 4. Launch asynchronous ingestion pipeline in background
    if is_pdf:
        asyncio.create_task(
            process_pdf_document(
                document_id=doc_id_str,
                collection_id=col_id_str,
                filename=filename,
                pdf_bytes=file_bytes,
                job_id=job_id,
            )
        )
    else:
        asyncio.create_task(
            process_csv_document(
                document_id=doc_id_str,
                collection_id=col_id_str,
                filename=filename,
                csv_bytes=file_bytes,
                job_id=job_id,
            )
        )

    return UploadResponse(
        document_id=doc_id_str,
        job_id=job_id,
        filename=filename,
        collection_id=col_id_str,
        status="processing",
        message=f"{doc_type.upper()} uploaded successfully. Ingestion pipeline running in background.",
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
