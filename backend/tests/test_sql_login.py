"""AI-written SQL runs on a connection with its own login, which can do nothing else."""
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from pydantic import ValidationError

from app.core import database as database_module
from app.core.config import Settings
from app.core.database import Database
from app.db import sql_roles

MAIN_URL = "postgresql://owner:secret@host/db"
SQL_URL = "postgresql://weave_sql:p%40ss'word@host/db"
ROLE = "weave_c_00000000000000000000000000000001"


def settings(**values):
    """Settings that ignore the local .env."""
    defaults = {"app_env": "development", "database_url": MAIN_URL, "sql_database_url": SQL_URL,
                "gemini_api_key": "x", "local_user_id": None}
    return Settings(_env_file=None, **{**defaults, **values})


class SettingsTests(unittest.TestCase):
    def test_user_and_password_are_decoded(self):
        self.assertEqual((settings().sql_user, settings().sql_password), ("weave_sql", "p@ss'word"))

    def test_only_development_works_without_the_login(self):
        self.assertIsNone(settings(sql_database_url=None).sql_user)
        for app_env in ("production", "staging"):
            with self.subTest(app_env), self.assertRaisesRegex(ValidationError, "SQL_DATABASE_URL is required"):
                settings(app_env=app_env, sql_database_url=None)
        settings(app_env="production")

    def test_unusable_logins_are_refused(self):
        for url in (MAIN_URL, "postgresql://weave_sql@host/db", "postgresql://host/db", 'postgresql://a"b:p@host/db'):
            with self.subTest(url), self.assertRaisesRegex(ValidationError, "SQL_DATABASE_URL needs"):
                settings(sql_database_url=url)

    def test_errors_and_settings_do_not_show_passwords(self):
        with self.assertRaises(ValidationError) as caught:
            settings(sql_database_url=MAIN_URL)
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("word@host", repr(settings()))


class FakePool:
    """A pool whose login has other rights, or not."""

    def __init__(self, has_other_rights=False):
        self.fetchval = AsyncMock(return_value=has_other_rights)
        self.terminate = Mock()
        self.conn = Mock(execute=AsyncMock(), fetch=AsyncMock(return_value=[]))
        self.conn.transaction = lambda readonly: self.acquire()

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


class PoolTests(unittest.IsolatedAsyncioTestCase):
    def use(self, pool, **values):
        self.create_pool = AsyncMock(return_value=pool)
        for patcher in (
            patch.object(database_module, "get_settings", lambda: settings(**values)),
            patch.object(database_module.asyncpg, "create_pool", self.create_pool),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        database = Database()
        database.pool = FakePool()
        return database

    async def test_ai_sql_never_uses_the_main_connection(self):
        pool = FakePool()
        database = self.use(pool)
        await database.fetch_all_readonly("SELECT 1", ROLE)
        await database.fetch_all_readonly("SELECT 1", ROLE)
        self.assertEqual(self.create_pool.await_count, 1)
        self.assertEqual(self.create_pool.await_args.kwargs["dsn"], SQL_URL)
        self.assertEqual(pool.conn.fetch.await_count, 2)
        database.pool.conn.fetch.assert_not_awaited()

    async def test_login_with_other_rights_is_never_used(self):
        for answer in (True, None):
            with self.subTest(answer):
                pool = FakePool(answer)
                database = self.use(pool)
                with self.assertRaisesRegex(RuntimeError, "too many rights"):
                    await database.fetch_all_readonly("SELECT 1", ROLE)
                pool.terminate.assert_called_once()
                self.assertIsNone(database.sql_pool)
                pool.conn.fetch.assert_not_awaited()
                database.pool.conn.fetch.assert_not_awaited()

    async def test_failed_connection_does_not_fall_back(self):
        database = self.use(FakePool())
        self.create_pool.side_effect = OSError("refused")
        with self.assertRaises(OSError):
            await database.fetch_all_readonly("SELECT 1", ROLE)
        database.pool.conn.fetch.assert_not_awaited()

    async def test_development_without_the_login_uses_the_main_connection(self):
        database = self.use(FakePool(), sql_database_url=None)
        await database.fetch_all_readonly("SELECT 1", ROLE)
        self.create_pool.assert_not_awaited()
        database.pool.conn.fetch.assert_awaited_once()


class LoginTests(unittest.IsolatedAsyncioTestCase):
    async def grant(self, **values):
        conn = Mock(execute=AsyncMock())
        with patch.object(sql_roles, "get_settings", lambda: settings(**values)):
            await sql_roles.grant_table(conn, UUID(int=1), "csv_doc_a")
        return [call.args[0] for call in conn.execute.await_args_list]

    async def test_login_can_switch_to_the_role_but_does_not_inherit_it(self):
        grant = f'GRANT "{ROLE}" TO "weave_sql" WITH SET TRUE, INHERIT FALSE;'
        self.assertIn(grant, await self.grant())
        self.assertNotIn("weave_sql", " ".join(await self.grant(sql_database_url=None)))

    async def test_existing_login_is_not_changed(self):
        for exists in (1, None):
            with self.subTest(exists):
                conn = Mock(execute=AsyncMock(), fetchval=AsyncMock(side_effect=[exists, "CREATE ..."]))

                @asynccontextmanager
                async def transaction():
                    yield conn

                with (
                    patch.object(sql_roles, "get_settings", settings),
                    patch.object(sql_roles, "db", Mock(transaction=transaction)),
                ):
                    await sql_roles.ensure_sql_login()
                self.assertEqual(conn.execute.await_count, 0 if exists else 1)


if __name__ == "__main__":
    unittest.main()
