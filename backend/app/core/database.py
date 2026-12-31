import asyncio
import logging
from typing import Any, Dict, List, Optional
from contextlib import asynccontextmanager
import asyncpg

from app.core.config import get_settings

logger = logging.getLogger("uvicorn.error")


# True if the login could do more than switch to the roles in db/sql_roles.py. Then leaving a role would be useful.
LOGIN_HAS_OTHER_RIGHTS_SQL = """
SELECT r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls
    OR EXISTS (
        SELECT 1 FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
        WHERE m.member = r.oid AND (m.inherit_option OR g.rolname !~ '^weave_c_[0-9a-f]{32}$')
    )
    OR EXISTS (
        SELECT 1 FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
          AND has_table_privilege(c.oid, 'SELECT, INSERT, UPDATE, DELETE')
    )
FROM pg_roles r WHERE r.rolname = session_user;
"""


def as_dsn(url: str) -> str:
    """Handle the postgres:// scheme, which Supabase provides."""
    return url.replace("postgres://", "postgresql://", 1) if url.startswith("postgres://") else url


class Database:
    """Thin hand-written asyncpg connection manager with raw SQL helpers."""

    def __init__(self) -> None:
        self.pool: Optional[asyncpg.Pool] = None
        self.sql_pool: Optional[asyncpg.Pool] = None  # for AI-written SQL, with its own login
        self._sql_pool_lock = asyncio.Lock()

    async def connect(self) -> None:
        """Create database connection pool."""
        settings = get_settings()
        try:
            # statement_cache_size=0 prevents PgBouncer / Supabase transaction pooler type introspection timeouts
            self.pool = await asyncpg.create_pool(
                dsn=as_dsn(settings.database_url),
                min_size=1,
                max_size=10,
                command_timeout=60,
                statement_cache_size=0,
            )
            logger.info("Database connection pool established.")
        except Exception as e:
            logger.warning(f"Database connection failed on startup (can connect later): {e}")
            self.pool = None

    async def disconnect(self) -> None:
        """Close the connection pools."""
        if self.sql_pool:
            await self.sql_pool.close()
            self.sql_pool = None
        if self.pool:
            await self.pool.close()
            self.pool = None
            logger.info("Database connection pool closed.")

    async def _ensure_pool(self) -> asyncpg.Pool:
        """Ensure connection pool is active, attempting reconnect if needed."""
        if not self.pool:
            await self.connect()
        if not self.pool:
            raise RuntimeError("Database connection is not available. Please check DATABASE_URL.")
        return self.pool

    async def ensure_sql_pool(self) -> asyncpg.Pool:
        """The pool for AI-written SQL. Fails if its login has rights that such SQL must not have."""
        url = get_settings().sql_database_url
        if not url:
            return await self._ensure_pool()  # development only, see Settings
        async with self._sql_pool_lock:
            if not self.sql_pool:
                pool = await asyncpg.create_pool(
                    dsn=as_dsn(url), min_size=1, max_size=5, command_timeout=60, statement_cache_size=0
                )
                try:
                    if await pool.fetchval(LOGIN_HAS_OTHER_RIGHTS_SQL) is not False:
                        raise RuntimeError("The login in SQL_DATABASE_URL has too many rights. Let Weave create it.")
                except BaseException:
                    pool.terminate()
                    raise
                self.sql_pool = pool
            return self.sql_pool

    async def fetch_all(self, query: str, *args: Any) -> List[Dict[str, Any]]:
        """Execute a query and return all rows as a list of dicts."""
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            records = await conn.fetch(query, *args)
            return [dict(record) for record in records]

    async def fetch_all_readonly(self, query: str, role: str, timeout_ms: int = 10_000) -> List[Dict[str, Any]]:
        """Run a query that must not change data, as a role with few permissions and with a time limit."""
        pool = await self.ensure_sql_pool()
        async with pool.acquire() as conn:
            async with conn.transaction(readonly=True):
                # SET LOCAL ends with the transaction, so it is safe with connection poolers
                await conn.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                await conn.execute(f'SET LOCAL ROLE "{role}"')
                records = await conn.fetch(query)
                return [dict(record) for record in records]

    async def fetch_one(self, query: str, *args: Any) -> Optional[Dict[str, Any]]:
        """Execute a query and return a single row as a dict, or None."""
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            record = await conn.fetchrow(query, *args)
            return dict(record) if record else None

    async def fetch_val(self, query: str, *args: Any) -> Any:
        """Execute a query and return a single scalar value."""
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            return await conn.fetchval(query, *args)

    async def execute(self, query: str, *args: Any) -> str:
        """Execute a single query without returning rows."""
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            return await conn.execute(query, *args)

    async def execute_many(self, query: str, args_list: List[tuple]) -> None:
        """Execute a query for multiple records in a batch."""
        if not args_list:
            return
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            await conn.executemany(query, args_list)

    @asynccontextmanager
    async def transaction(self):
        """Context manager for running multiple operations within a database transaction."""
        pool = await self._ensure_pool()
        async with pool.acquire() as conn:
            async with conn.transaction():
                yield conn

    async def check_health(self) -> Dict[str, Any]:
        """Verify DB connectivity."""
        # Intentional lazy reconnect-on-check behavior: allows the health endpoint
        # to recover if the database connection was temporarily unavailable at startup.
        if not self.pool:
            await self.connect()

        if not self.pool:
            return {
                "status": "unreachable",
                "error": "No database pool available",
            }

        try:
            async with self.pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
                return {
                    "status": "connected",
                }
        except Exception as e:
            logger.error(f"Database health check query failed: {e}")
            settings = get_settings()
            err_msg = str(e) if settings.app_env != "production" else "Database query failed"
            return {
                "status": "unreachable",
                "error": err_msg,
            }


db = Database()
