"""One database role per collection, which can read only that collection's CSV tables.

AI-written SQL runs as this role, so the database refuses other tables even if sql_guard misses one.
The connection has its own login (SQL_DATABASE_URL), which can only switch to these roles, so leaving a role
gives nothing by itself. It could still switch to another collection's role, so sql_guard must keep rejecting
set_config.
"""
import logging
from collections import defaultdict
from uuid import UUID

from app.core.config import get_settings
from app.core.database import db

logger = logging.getLogger("uvicorn.error")


def role_name(collection_id: UUID) -> str:
    return f"weave_c_{collection_id.hex}"


async def ensure_sql_login() -> None:
    """Create the login that runs AI-written SQL. An existing one is not changed."""
    settings = get_settings()
    if not settings.sql_user:
        logger.warning("SQL_DATABASE_URL is not set, so AI-written SQL uses the main database login.")
        return
    async with db.transaction() as conn:
        if await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1;", settings.sql_user):
            return
        # CREATE ROLE takes no parameters, so the database quotes the values
        create = await conn.fetchval(
            "SELECT format('CREATE ROLE %I LOGIN NOINHERIT PASSWORD %L', $1::text, $2::text);",
            settings.sql_user, settings.sql_password,
        )
        await conn.execute(create)


async def grant_table(conn, collection_id: UUID, table_name: str) -> None:
    """Let the collection's role read a CSV table, and create the role if it is new. Needs a transaction."""
    role = role_name(collection_id)
    # A role being created by another transaction gives unique_violation instead of duplicate_object
    await conn.execute(f"""
        DO $$ BEGIN
            CREATE ROLE "{role}" NOLOGIN;
        EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL;
        END $$;
    """)
    # The app may switch to the role, but does not gain or lose anything by having it
    await conn.execute(f'GRANT "{role}" TO CURRENT_USER WITH SET TRUE, INHERIT FALSE;')
    if sql_user := get_settings().sql_user:
        await conn.execute(f'GRANT "{role}" TO "{sql_user}" WITH SET TRUE, INHERIT FALSE;')
    await conn.execute(f'GRANT SELECT ON "{table_name}" TO "{role}";')


async def drop_role(conn, collection_id: UUID) -> None:
    """Drop the collection's CSV tables first: a role that can still read a table cannot be dropped."""
    await conn.execute(f'DROP ROLE IF EXISTS "{role_name(collection_id)}";')


# The CSV tables that their collection's role cannot read, or whose role does not exist or is closed to the login $1.
# Without a login, $1 is NULL and the last check is ignored.
TABLES_WITHOUT_ACCESS_SQL = """
SELECT c.collection_id, c.table_name
FROM csv_tables c
LEFT JOIN pg_roles r ON r.rolname = 'weave_c_' || replace(c.collection_id::text, '-', '')
WHERE to_regclass(quote_ident(c.table_name)) IS NOT NULL
  AND (r.oid IS NULL OR NOT has_table_privilege(r.oid, to_regclass(quote_ident(c.table_name))::oid, 'SELECT')
       OR NOT pg_has_role($1::name, r.oid, 'SET'));
"""


async def ensure_roles() -> None:
    """Give access to CSV tables that are older than these roles, or whose earlier attempt failed."""
    try:
        await ensure_sql_login()
        rows = await db.fetch_all(TABLES_WITHOUT_ACCESS_SQL, get_settings().sql_user)
    except Exception as e:
        logger.error(f"Could not check the database roles for CSV questions: {e}")
        return

    tables = defaultdict(list)
    for row in rows:
        tables[row["collection_id"]].append(row["table_name"])
    for collection_id, names in tables.items():
        try:
            async with db.transaction() as conn:
                for name in names:
                    await grant_table(conn, collection_id, name)
        except Exception as e:
            logger.error(f"CSV questions will not work in collection {collection_id}, because its role failed: {e}")

    try:
        await db.ensure_sql_pool()
    except Exception as e:
        logger.error(f"CSV questions will not work, because their database login failed: {e}")
