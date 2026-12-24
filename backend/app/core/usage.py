"""Question limits for the public demo, which protect the shared AI quota."""
import time
from collections import deque

from app.core.config import get_settings
from app.core.database import db

LIMIT_MESSAGE = "The demo has reached its question limit. Please try again later."

# One statement, so that two questions at the same moment are both counted.
# It returns no row once the limit is reached. Days follow Pacific time, when Gemini's daily quota resets.
CLAIM_SQL = """
INSERT INTO usage_daily (day, chat_requests)
VALUES ((NOW() AT TIME ZONE 'America/Los_Angeles')::date, 1)
ON CONFLICT (day) DO UPDATE SET chat_requests = usage_daily.chat_requests + 1
WHERE usage_daily.chat_requests < $1
RETURNING chat_requests;
"""

recent_requests: deque[float] = deque()


class UsageLimitReached(Exception):
    """The demo has no questions left for this minute or day."""

    def __init__(self, message: str = LIMIT_MESSAGE) -> None:
        super().__init__(message)
        self.message = message


def claim_minute(limit: int) -> None:
    """Count a question in memory. It never awaits, so other requests cannot run in between."""
    now = time.monotonic()
    while recent_requests and now - recent_requests[0] >= 60:
        recent_requests.popleft()
    if len(recent_requests) >= limit:
        raise UsageLimitReached()
    recent_requests.append(now)


async def claim_chat_request() -> None:
    """Count one question, or raise UsageLimitReached. Does nothing outside demo mode."""
    settings = get_settings()
    if not settings.demo_mode:
        return
    claim_minute(settings.chat_minute_limit)
    # Kept in the database, so that the count survives restarts
    if await db.fetch_val(CLAIM_SQL, settings.chat_daily_limit) is None:
        raise UsageLimitReached()
