"""The only way to load a collection or document by ID: someone else's looks like one that does not exist."""
from uuid import UUID

from fastapi import HTTPException

from app.core.auth import Caller
from app.core.database import db

COLLECTION_SQL = """
SELECT id, name, description, created_at
FROM collections
WHERE id = $1 AND owner_id = $2;
"""

DOCUMENT_SQL = """
SELECT d.id, d.collection_id, d.filename, d.type, d.total_pages
FROM documents d
JOIN collections c ON c.id = d.collection_id
WHERE d.id = $1 AND c.owner_id = $2;
"""


async def _load(sql: str, row_id: str, caller: Caller, noun: str) -> dict:
    try:
        row_uuid = UUID(row_id)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid {noun} UUID format.")
    row = await db.fetch_one(sql, row_uuid, caller.owner_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"{noun.capitalize()} not found.")
    return row


async def get_collection(collection_id: str, caller: Caller) -> dict:
    return await _load(COLLECTION_SQL, collection_id, caller, "collection")


async def get_document(document_id: str, caller: Caller) -> dict:
    return await _load(DOCUMENT_SQL, document_id, caller, "document")
