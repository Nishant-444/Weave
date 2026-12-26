"""Shared by the API tests."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

from app.core import auth
from app.core.auth import Caller

OWNER = Caller("user_a")
OTHER = Caller("user_b")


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
