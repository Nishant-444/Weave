"""Shared by the API tests."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

from app.core import auth, usage
from app.core.auth import Caller

OWNER = Caller("user_a")
OTHER = Caller("user_b")
GUEST = Caller("guest_33333333-3333-3333-3333-333333333333", is_guest=True)


class FakeCounts:
    """The usage_counts table of one day, for the statements in app.core.usage."""

    def __init__(self, test, **counts):
        self.counts = counts
        fake = Mock(fetch_all=self.fetch_all, fetch_val=self.fetch_val, execute=self.execute)
        patcher = patch.object(usage, "db", fake)
        patcher.start()
        test.addCleanup(patcher.stop)
        usage.recent_requests.clear()
        test.addCleanup(usage.recent_requests.clear)

    async def fetch_all(self, sql, keys):
        assert sql == usage.TODAY_SQL
        return [{"key": key, "count": self.counts[key]} for key in keys if key in self.counts]

    async def fetch_val(self, sql, key, limit):
        assert sql == usage.CLAIM_SQL
        if self.counts.get(key, 0) >= limit:
            return None
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    async def execute(self, sql, keys):
        if sql == usage.RECORD_SQL:
            for key in keys:
                self.counts[key] = self.counts.get(key, 0) + 1
        else:
            assert sql == usage.RETURN_SQL
            self.counts[keys] -= 1


def sign_in(test, caller=OWNER):
    """Make every request of this test come from caller."""
    patcher = patch.object(auth, "identify", lambda request: caller)
    patcher.start()
    test.addCleanup(patcher.stop)


def fake_transaction(**results):
    """A connection that records its statements, and a replacement for db.transaction that gives it."""
    conn = Mock(**{name: AsyncMock(return_value=results.get(name)) for name in ("fetch", "fetchrow", "fetchval", "execute")})

    @asynccontextmanager
    async def transaction():
        yield conn

    return conn, transaction
