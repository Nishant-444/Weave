from typing import List
from fastapi import APIRouter, Depends, Query

from app.core.auth import Caller, current_caller
from app.core.database import db
from app.core.ownership import get_collection
from app.models.insight import Insight

router = APIRouter(tags=["insights"])


@router.get("/insights", response_model=List[Insight], summary="List key metrics for a collection")
async def list_insights(
    collection_id: str = Query(..., description="Collection UUID"),
    caller: Caller = Depends(current_caller),
) -> List[Insight]:
    """Metrics saved during ingestion, newest document first (PRD Section 3.4)."""
    collection = await get_collection(collection_id, caller)
    rows = await db.fetch_all(
        """
        SELECT i.document_id, d.filename AS source_file, i.type, i.metric, i.value,
               i.page_num, i.snippet, i.sql_query
        FROM insights i
        JOIN documents d ON d.id = i.document_id
        WHERE i.collection_id = $1
        ORDER BY d.uploaded_at DESC, d.id, i.position;
        """,
        collection["id"],
    )
    return [Insight(**{**r, "document_id": str(r["document_id"])}) for r in rows]
