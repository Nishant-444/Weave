"""AI-written SQL runs as a role that can read only one collection's CSV tables."""
import unittest
from types import SimpleNamespace
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch
from uuid import UUID

import asyncpg

from app.core import database as database_module
from app.core.database import Database
from app.db import schema, sql_roles
from app.services import csv_ingest_pipeline, ingest_queue

COLLECTION = UUID(int=1)
DOCUMENT = UUID(int=2)
ROLE = "weave_c_00000000000000000000000000000001"
CSV_TABLE = f"csv_doc_{DOCUMENT.hex}"


def setUpModule():
    """Without a login for AI-written SQL, whatever the local .env says. test_sql_login.py covers the login."""
    without_login = SimpleNamespace(sql_database_url=None, sql_user=None)
    for module in (database_module, sql_roles):
        patcher = patch.object(module, "get_settings", lambda: without_login)
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)


class FakeConnection:
    """Records every statement, and where transactions begin and end."""

    def __init__(self, fail_on=None, error=None):
        self.statements = []
        self.fail_on, self.error = fail_on, error

    @asynccontextmanager
    async def transaction(self, readonly=False):
        self.statements.append("BEGIN READ ONLY" if readonly else "BEGIN")
        try:
            yield self
        except BaseException:
            self.statements.append("ROLLBACK")
            raise
        self.statements.append("COMMIT")

    async def execute(self, sql, *args):
        self.statements.append(" ".join(sql.split()))
        if self.fail_on and self.fail_on in sql:
            raise self.error

    async def executemany(self, sql, args):
        await self.execute(sql)

    async def fetch(self, sql, *args):
        await self.execute(sql)
        return []

    async def fetchval(self, sql, *args):
        await self.execute(sql, *args)
        return args[0]


class FakePool:
    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


def position(statements, text):
    """Where the only statement containing text is."""
    [index] = [i for i, sql in enumerate(statements) if text in sql]
    return index


class RoleTests(unittest.IsolatedAsyncioTestCase):
    def test_role_name_is_fixed_by_the_collection(self):
        self.assertEqual(sql_roles.role_name(UUID(int=1)), ROLE)

    async def test_readonly_query_switches_role_first(self):
        conn = FakeConnection()
        database = Database()
        database.pool = FakePool(conn)
        await database.fetch_all_readonly("SELECT 1", ROLE)
        self.assertEqual(conn.statements, [
            "BEGIN READ ONLY",
            "SET LOCAL statement_timeout = 10000",
            f'SET LOCAL ROLE "{ROLE}"',
            "SELECT 1",
            "COMMIT",
        ])

    async def test_grant_creates_the_role_before_using_it(self):
        conn = FakeConnection()
        await sql_roles.grant_table(conn, COLLECTION, CSV_TABLE)
        create = position(conn.statements, f'CREATE ROLE "{ROLE}" NOLOGIN')
        # Another upload may have just created it, committed or not
        self.assertIn("duplicate_object OR unique_violation", conn.statements[create])
        self.assertLess(create, position(conn.statements, f'GRANT "{ROLE}" TO CURRENT_USER WITH SET TRUE, INHERIT FALSE'))
        self.assertLess(create, position(conn.statements, f'GRANT SELECT ON "{CSV_TABLE}" TO "{ROLE}"'))


class EnsureRolesTests(unittest.IsolatedAsyncioTestCase):
    async def ensure(self, conn, rows):
        database = Database()
        database.pool = FakePool(conn)
        with (
            patch.object(sql_roles, "db", database),
            patch.object(database, "fetch_all", AsyncMock(return_value=rows)),
        ):
            await sql_roles.ensure_roles()

    async def test_older_csv_tables_are_granted_together(self):
        conn = FakeConnection()
        await self.ensure(conn, [
            {"collection_id": COLLECTION, "table_name": "csv_doc_a"},
            {"collection_id": COLLECTION, "table_name": "csv_doc_b"},
        ])
        # One transaction, or a restart halfway would skip the second table for ever
        self.assertEqual(conn.statements.count("BEGIN"), 1)
        for table in ("csv_doc_a", "csv_doc_b"):
            position(conn.statements, f'GRANT SELECT ON "{table}"')

    async def test_failure_is_logged_and_other_collections_continue(self):
        conn = FakeConnection("csv_doc_a", asyncpg.UndefinedTableError("missing"))
        with self.assertLogs("uvicorn.error", level="ERROR"):
            await self.ensure(conn, [
                {"collection_id": COLLECTION, "table_name": "csv_doc_a"},
                {"collection_id": UUID(int=3), "table_name": "csv_doc_b"},
            ])
        position(conn.statements, 'GRANT SELECT ON "csv_doc_b"')

    async def test_schema_setup_survives_a_role_failure(self):
        with (
            patch.object(schema.db, "execute", AsyncMock()),
            patch.object(sql_roles.db, "fetch_all", AsyncMock(side_effect=RuntimeError("no"))) as fetch,
            self.assertLogs("uvicorn.error", level="ERROR"),
        ):
            await schema.init_schema()
        fetch.assert_awaited_once()


class CsvRegistrationTests(unittest.IsolatedAsyncioTestCase):
    async def ingest(self, conn):
        database = Database()
        database.pool = FakePool(conn)
        with (
            patch.object(csv_ingest_pipeline, "db", database),
            patch.object(ingest_queue, "db", database),
            patch.object(csv_ingest_pipeline, "save_csv_insights", AsyncMock()),
            patch.object(csv_ingest_pipeline.embedding_service, "embed_texts", lambda texts: [[0.0]] * len(texts)),
        ):
            await csv_ingest_pipeline.process_csv_document(str(DOCUMENT), str(COLLECTION), "f.csv", b"x\n1\n", "job")
        return conn.statements

    async def test_csv_is_registered_and_granted_in_one_transaction(self):
        statements = await self.ingest(FakeConnection())
        registered = statements[statements.index("BEGIN"):statements.index("COMMIT")]
        # Locking the collection makes a deletion at the same moment wait, or this wait for it
        lock = position(registered, "FROM collections WHERE id = $1 FOR NO KEY UPDATE")
        insert = position(registered, "INSERT INTO csv_tables")
        self.assertLess(lock, insert)
        self.assertLess(insert, position(registered, f'GRANT SELECT ON "{CSV_TABLE}"'))
        self.assertFalse([sql for sql in statements if "DROP TABLE" in sql])

    async def test_failed_registration_drops_the_csv_table(self):
        error = asyncpg.ForeignKeyViolationError("the document is gone")
        with self.assertLogs("uvicorn.error", level="ERROR"):
            statements = await self.ingest(FakeConnection("INSERT INTO csv_tables", error))
        self.assertGreater(
            position(statements, f'DROP TABLE IF EXISTS "{CSV_TABLE}"'), statements.index("ROLLBACK"))


if __name__ == "__main__":
    unittest.main()
