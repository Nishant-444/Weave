"""The only way to load a collection or document by ID: someone else's looks like one that does not exist."""
from uuid import UUID

from fastapi import HTTPException

from app.core.auth import Caller
from app.core.database import db
from app.core.errors import Refused

SAMPLE_OWNER = "sample"  # owns the one collection that everyone can read
IS_SAMPLE = f"(c.owner_id = '{SAMPLE_OWNER}') AS is_sample"

COLLECTION_SQL = f"""
SELECT c.id, c.name, c.description, c.created_at, {IS_SAMPLE}
FROM collections c
WHERE c.id = $1 AND (c.owner_id = $2 OR c.owner_id = '{SAMPLE_OWNER}');
"""

DOCUMENT_SQL = f"""
SELECT d.id, d.collection_id, d.filename, d.type, d.total_pages, {IS_SAMPLE}
FROM documents d
JOIN collections c ON c.id = d.collection_id
WHERE d.id = $1 AND (c.owner_id = $2 OR c.owner_id = '{SAMPLE_OWNER}');
"""


async def _load(sql: str, row_id: str, caller: Caller, write: bool, noun: str) -> dict:
    try:
        row_uuid = UUID(row_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid {noun} UUID format.")
    row = await db.fetch_one(sql, row_uuid, caller.owner_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"{noun.capitalize()} not found.")
    if write and row["is_sample"]:
        raise Refused(403, "The sample cannot be changed.", "sample")
    return row


async def get_collection(collection_id: str, caller: Caller, write: bool = False) -> dict:
    """Use write=True to change the collection or its documents. Messages belong to the caller, not to it."""
    return await _load(COLLECTION_SQL, collection_id, caller, write, "collection")


async def get_document(document_id: str, caller: Caller, write: bool = False) -> dict:
    return await _load(DOCUMENT_SQL, document_id, caller, write, "document")
