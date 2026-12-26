import logging
import time

from fastapi import APIRouter, HTTPException, Request

from app.core.webhooks import InvalidWebhook, delete_user_data, verify_webhook

logger = logging.getLogger("uvicorn.error")
router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/clerk", summary="Delete a person's data when Clerk says that their account was deleted")
async def clerk_webhook(request: Request) -> dict[str, bool]:
    """Open to everyone, so it trusts only the signature. After an error, Clerk sends the message again."""
    try:
        event = verify_webhook(request.headers, await request.body(), time.time())
    except InvalidWebhook as e:
        logger.warning(f"Refused a message to the Clerk webhook: {e}")
        raise HTTPException(status_code=400, detail="Invalid message.")

    if isinstance(event, dict) and event.get("type") == "user.deleted":
        user_id = (event.get("data") or {}).get("id")
        # Never the sample or a trial, which are owners too
        if isinstance(user_id, str) and user_id.startswith("user_"):
            try:
                count = await delete_user_data(user_id)
            except Exception as e:
                logger.error(f"Could not delete the data of {user_id}: {e!r}")
                raise HTTPException(status_code=500, detail="Please send this again.")
            logger.info(f"Account {user_id} was deleted, with its {count} chats.")
    return {"received": True}
