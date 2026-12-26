from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.core.auth import Caller, current_caller, sign_in_required
from app.core.config import get_settings
from app.core.database import db
from app.core.guests import claim_guest, create_guest
from app.core.usage import UPLOADS_PER_GUEST
from app.models.guest import ClaimResponse, GuestCreated, GuestStatus

router = APIRouter(prefix="/guest", tags=["guest"])


def what_is_left(guest: dict) -> dict:
    limit = get_settings().questions_per_guest
    return {
        "questions_left": max(0, limit - guest["questions_used"]) if limit else None,
        "uploads_left": max(0, UPLOADS_PER_GUEST - guest["uploads_used"]),
        "expires_at": guest["expires_at"],
    }


@router.post("", response_model=GuestCreated, status_code=status.HTTP_201_CREATED, summary="Start a trial without an account")
async def start_trial() -> GuestCreated:
    token, guest = await create_guest()
    return GuestCreated(token=token, **what_is_left(guest))


@router.get("", response_model=GuestStatus, summary="What is left of your trial")
async def read_trial(caller: Caller = Depends(current_caller)) -> GuestStatus:
    guest = caller.is_guest and await db.fetch_one(
        "SELECT questions_used, uploads_used, expires_at FROM guests WHERE id = $1;", caller.guest_id)
    if not guest:
        raise HTTPException(status_code=404, detail="You have no trial.")
    return GuestStatus(**what_is_left(guest))


@router.post("/claim", response_model=ClaimResponse, summary="Move a trial's chat to your account")
async def claim_trial(
    x_guest_token: Optional[str] = Header(default=None), caller: Caller = Depends(current_caller),
) -> ClaimResponse:
    """Needs both the sign-in token and X-Guest-Token. Repeating it is harmless."""
    if caller.is_guest:
        raise sign_in_required()
    try:
        return ClaimResponse(collection_id=await claim_guest(x_guest_token or "", caller.owner_id))
    except LookupError:
        raise HTTPException(status_code=404, detail="Trial not found.")
