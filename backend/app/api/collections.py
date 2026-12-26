import logging
from typing import List

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import Caller, current_caller
from app.core.database import db
from app.core.ownership import get_collection
from app.db.sql_roles import drop_role
from app.models.collection import CollectionCreate, CollectionResponse

logger = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/collections", tags=["collections"])


@router.get("", response_model=List[CollectionResponse], summary="List your collections")
async def list_collections(caller: Caller = Depends(current_caller)) -> List[CollectionResponse]:
    """List the caller's collections with their respective document count."""
    query = """
    SELECT 
        c.id, 
        c.name, 
        c.description, 
        c.created_at,
        COUNT(d.id)::int AS document_count
    FROM collections c
    LEFT JOIN documents d ON d.collection_id = c.id
    WHERE c.owner_id = $1
    GROUP BY c.id
    ORDER BY c.created_at ASC;
    """
    rows = await db.fetch_all(query, caller.owner_id)
    return [
        CollectionResponse(
            id=str(row["id"]),
            name=row["name"],
            description=row.get("description"),
            created_at=row["created_at"],
            document_count=row["document_count"],
        )
        for row in rows
    ]


@router.post("", response_model=CollectionResponse, status_code=status.HTTP_201_CREATED, summary="Create a new collection")
async def create_collection(payload: CollectionCreate, caller: Caller = Depends(current_caller)) -> CollectionResponse:
    """Create a collection that only the caller can use."""
    query = """
    INSERT INTO collections (name, description, owner_id)
    VALUES ($1, $2, $3)
    RETURNING id, name, description, created_at;
    """
    try:
        row = await db.fetch_one(query, payload.name, payload.description, caller.owner_id)
    except asyncpg.UniqueViolationError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You already have a chat named '{payload.name}'.",
        )
    if not row:
        raise HTTPException(status_code=500, detail="Failed to create collection.")

    return CollectionResponse(
        id=str(row["id"]),
        name=row["name"],
        description=row.get("description"),
        created_at=row["created_at"],
        document_count=0,
    )


@router.get("/{collection_id}", response_model=CollectionResponse, summary="Get collection by ID")
async def read_collection(collection_id: str, caller: Caller = Depends(current_caller)) -> CollectionResponse:
    """Get details of a specific collection."""
    row = await get_collection(collection_id, caller)
    document_count = await db.fetch_val("SELECT COUNT(*) FROM documents WHERE collection_id = $1;", row["id"])

    return CollectionResponse(
        id=str(row["id"]),
        name=row["name"],
        description=row.get("description"),
        created_at=row["created_at"],
        document_count=document_count,
    )


@router.delete("/{collection_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a collection and its data")
async def delete_collection(collection_id: str, caller: Caller = Depends(current_caller)) -> None:
    """Delete a collection with its documents, chunks, insights and CSV tables."""
    col_uuid = (await get_collection(collection_id, caller))["id"]

    async with db.transaction() as conn:
        # A CSV being registered at the same moment waits for this, or this waits for it
        await conn.execute("SELECT 1 FROM collections WHERE id = $1 FOR UPDATE;", col_uuid)

        # Each CSV has its own table, which the cascade below does not reach.
        # If the server stopped while loading a CSV, its table is not in csv_tables.
        tables = await conn.fetch(
            "SELECT table_name FROM csv_tables WHERE collection_id = $1 "
            "UNION SELECT 'csv_doc_' || replace(id::text, '-', '') FROM documents "
            "WHERE collection_id = $1 AND type = 'csv';",
            col_uuid,
        )
        for table in tables:
            await conn.execute(f'DROP TABLE IF EXISTS "{table["table_name"]}";')

        await drop_role(conn, col_uuid)
        await conn.execute("DELETE FROM collections WHERE id = $1;", col_uuid)
