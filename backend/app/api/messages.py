from typing import List

from fastapi import APIRouter, Depends, status

from app.core.auth import Caller, current_caller
from app.core.ownership import get_collection
from app.models.chat import SavedMessage
from app.services.chat_history import clear_messages, load_messages

router = APIRouter(prefix="/collections/{collection_id}/messages", tags=["chat"])


@router.get("", response_model=List[SavedMessage], summary="Your saved chat, oldest first")
async def read_messages(collection_id: str, caller: Caller = Depends(current_caller)) -> List[SavedMessage]:
    collection = await get_collection(collection_id, caller)
    return await load_messages(collection["id"], caller.owner_id)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Delete your messages, and keep the documents")
async def delete_messages(collection_id: str, caller: Caller = Depends(current_caller)) -> None:
    collection = await get_collection(collection_id, caller)
    await clear_messages(collection["id"], caller.owner_id)
