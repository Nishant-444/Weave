import logging
from typing import List

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, status

from app.core.auth import Caller, current_caller
from app.core.database import db
from app.core.errors import Refused
from app.core.ownership import IS_SAMPLE, SAMPLE_OWNER, get_collection
from app.db.deletion import delete_collection_data
from app.models.collection import CollectionCreate, CollectionResponse

logger = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/collections", tags=["collections"])


@router.get("", response_model=List[CollectionResponse], summary="List your collections")
async def list_collections(caller: Caller = Depends(current_caller)) -> List[CollectionResponse]:
    """List the caller's collections, then the sample, with their respective document count."""
    query = f"""
    SELECT 
        c.id, 
        c.name, 
        c.description, 
        c.created_at,
        {IS_SAMPLE},
        COUNT(d.id)::int AS document_count
    FROM collections c
    LEFT JOIN documents d ON d.collection_id = c.id
    WHERE c.owner_id = $1 OR c.owner_id = '{SAMPLE_OWNER}'
    GROUP BY c.id
    ORDER BY is_sample, c.created_at ASC;
    """
    rows = await db.fetch_all(query, caller.owner_id)
    return [
        CollectionResponse(
            id=str(row["id"]),
            name=row["name"],
            description=row.get("description"),
            created_at=row["created_at"],
            document_count=row["document_count"],
            is_sample=row["is_sample"],
        )
        for row in rows
    ]


@router.post("", response_model=CollectionResponse, status_code=status.HTTP_201_CREATED, summary="Create a new collection")
async def create_collection(payload: CollectionCreate, caller: Caller = Depends(current_caller)) -> CollectionResponse:
    """Create a collection that only the caller can use. A guest's is created by their upload."""
    if caller.is_guest:
        raise Refused(403, "Sign up free to start another chat.", "sign_up")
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
        is_sample=row["is_sample"],
    )


@router.delete("/{collection_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a collection and its data")
async def delete_collection(collection_id: str, caller: Caller = Depends(current_caller)) -> None:
    """Delete a collection with its documents, chunks, insights and CSV tables."""
    col_uuid = (await get_collection(collection_id, caller, write=True))["id"]
    async with db.transaction() as conn:
        await delete_collection_data(conn, col_uuid)
