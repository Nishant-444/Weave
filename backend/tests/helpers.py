"""Shared by the API tests."""
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

from app.core.auth import Caller, current_caller
from app.main import app

OWNER = Caller("user_a")
OTHER = Caller("user_b")


def sign_in(test, caller=OWNER):
    """Make every request of this test come from caller."""
    app.dependency_overrides[current_caller] = lambda: caller
    test.addCleanup(app.dependency_overrides.pop, current_caller, None)


def fake_transaction(**results):
    """A connection that records its statements, and a replacement for db.transaction that gives it."""
    conn = Mock(**{name: AsyncMock(return_value=results.get(name)) for name in ("fetch", "fetchrow", "fetchval", "execute")})

    @asynccontextmanager
    async def transaction():
        yield conn

    return conn, transaction
