"""Shared by the API tests."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

from app.core import auth, usage
from app.core.auth import Caller

OWNER = Caller("user_a")
OTHER = Caller("user_b")
GUEST = Caller("guest_33333333-3333-3333-3333-333333333333", is_guest=True)


class FakeCounts:
    """The usage_counts table of one day, and one guest, for the statements in app.core.usage."""

    def __init__(self, test, **counts):
        self.counts = counts
        self.guest = {"questions_used": 0, "uploads_used": 0}
        fake = Mock(fetch_all=self.fetch_all, fetch_val=self.fetch_val, execute=self.execute)
        patcher = patch.object(usage, "db", fake)
        patcher.start()
        test.addCleanup(patcher.stop)
        for kept in (usage.recent_requests, usage.reservations):
            kept.clear()
            test.addCleanup(kept.clear)

    async def fetch_all(self, sql, keys):
        assert sql == usage.TODAY_SQL
        return [{"key": key, "count": self.counts[key]} for key in keys if key in self.counts]

    async def fetch_val(self, sql, key, limit=None):
        if sql == usage.UPLOADS_USED_SQL:
            assert key == GUEST.guest_id
            return self.guest["uploads_used"]
        if sql in (usage.CLAIM_GUEST_QUESTION_SQL, usage.CLAIM_GUEST_UPLOAD_SQL):
            assert key == GUEST.guest_id
            column = "questions_used" if sql == usage.CLAIM_GUEST_QUESTION_SQL else "uploads_used"
            if 0 < limit <= self.guest[column]:
                return None
            self.guest[column] += 1
            return self.guest[column]
        assert sql == usage.CLAIM_SQL
        if self.counts.get(key, 0) >= limit:
            return None
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def execute(self, sql, keys):
        if sql == usage.RECORD_SQL:
            for key in keys:
                self.counts[key] = self.counts.get(key, 0) + 1
        elif sql == usage.RETURN_GUEST_QUESTION_SQL:
            assert keys == GUEST.guest_id
            self.guest["questions_used"] -= 1
        else:
            assert sql == usage.RETURN_SQL
            self.counts[keys] -= 1


def sign_in(test, caller=OWNER):
    """Make every request of this test come from caller."""
    patcher = patch.object(auth, "identify", AsyncMock(return_value=caller))
    patcher.start()
    test.addCleanup(patcher.stop)


def fake_transaction(**results):
    """A connection that records its statements, and a replacement for db.transaction that gives it."""
    conn = Mock(**{name: AsyncMock(return_value=results.get(name)) for name in ("fetch", "fetchrow", "fetchval", "execute")})

    @asynccontextmanager
    async def transaction():
        yield conn

    return conn, transaction
