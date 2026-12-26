"""Limits that protect the shared AI quota. All are settings, and 0 turns one off."""
import logging
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Iterator

from app.core.config import get_settings
from app.core.database import db

if TYPE_CHECKING:
    from app.core.auth import Caller

logger = logging.getLogger("uvicorn.error")

# Days follow Pacific time, when Gemini's daily quota resets
TODAY = "(NOW() AT TIME ZONE 'America/Los_Angeles')::date"

# One statement, so that two requests at the same moment are both counted.
# It returns no row once the limit is reached.
CLAIM_SQL = f"""
INSERT INTO usage_counts (day, key, count)
VALUES ({TODAY}, $1, 1)
ON CONFLICT (day, key) DO UPDATE SET count = usage_counts.count + 1
WHERE usage_counts.count < $2
RETURNING count;
"""

RETURN_SQL = f"UPDATE usage_counts SET count = count - 1 WHERE day = {TODAY} AND key = $1 AND count > 0;"

RECORD_SQL = f"""
INSERT INTO usage_counts (day, key, count)
SELECT {TODAY}, key, 1 FROM unnest($1::text[]) AS key
ON CONFLICT (day, key) DO UPDATE SET count = usage_counts.count + 1;
"""

TODAY_SQL = f"SELECT key, count FROM usage_counts WHERE day = {TODAY} AND key = ANY($1::text[]);"

AI_MESSAGE = "Weave has reached its AI limit for now. Please try again later."

recent_requests: deque[float] = deque()  # when each AI request of the last minute was sent
for_guest: ContextVar[bool] = ContextVar("for_guest", default=False)


class LimitReached(Exception):
    """Refused because of a limit. main.py turns it into 429, and the page uses the code to decide what to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@contextmanager
def counting_for(caller: "Caller") -> Iterator[None]:
    """Count the AI requests made inside as this caller's. Tasks started inside are included."""
    previous = for_guest.get()
    for_guest.set(caller.is_guest)
    try:
        yield
    finally:
        # Not reset(token), which fails when a streamed answer is closed by another task
        for_guest.set(previous)


async def record_ai_request() -> None:
    """Count one request to Gemini. Called just before it is sent, and never fails."""
    recent_requests.append(time.monotonic())
    try:
        await db.execute(RECORD_SQL, ["ai", "ai_guest"] if for_guest.get() else ["ai"])
    except Exception as e:
        logger.error(f"Could not count an AI request: {e!r}")


async def check_ai_requests(caller: "Caller") -> None:
    """Raise LimitReached unless there is room. An answer that has started may finish slightly over the limits."""
    settings = get_settings()
    now = time.monotonic()
    while recent_requests and now - recent_requests[0] >= 60:
        recent_requests.popleft()
    if 0 < settings.ai_requests_per_minute <= len(recent_requests):
        raise LimitReached("ai_quota", AI_MESSAGE)

    limits = {"ai": settings.ai_requests_per_day}
    if caller.is_guest:
        limits["ai_guest"] = settings.guest_ai_requests_per_day
    # Kept in the database, so that the counts survive restarts
    counts = {row["key"]: row["count"] for row in await db.fetch_all(TODAY_SQL, list(limits))}
    if any(0 < limit <= counts.get(key, 0) for key, limit in limits.items()):
        raise LimitReached("ai_quota", AI_MESSAGE)


async def claim_question(caller: "Caller") -> None:
    """Count one question, or raise LimitReached."""
    await check_ai_requests(caller)
    limit = get_settings().questions_per_user_day
    if limit and await db.fetch_val(CLAIM_SQL, f"questions:{caller.owner_id}", limit) is None:
        raise LimitReached(
            "user_questions",
            f"You have used today's {limit} questions. More are available after midnight Pacific time.",
        )


async def return_question(caller: "Caller") -> None:
    """Give back a question that Weave or the AI provider could not answer. Never fails."""
    try:
        await db.execute(RETURN_SQL, f"questions:{caller.owner_id}")
    except Exception as e:
        logger.error(f"Could not give a question back: {e!r}")
