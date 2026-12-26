from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class GuestStatus(BaseModel):
    questions_left: Optional[int] = Field(..., description="null when there is no limit")
    uploads_left: int
    expires_at: datetime


class GuestCreated(GuestStatus):
    token: str = Field(..., description="Send it as X-Guest-Token. It is returned only once.")


class ClaimResponse(BaseModel):
    collection_id: Optional[UUID] = Field(..., description="The chat that was moved, or null when there was none")
