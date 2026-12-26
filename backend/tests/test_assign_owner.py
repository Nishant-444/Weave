"""Collections from before accounts existed can be given to one user."""
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, patch

import asyncpg

from app.db import assign_owner, schema


class AssignOwnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.execute = AsyncMock(return_value="UPDATE 3")
        for name, mock in {"execute": self.execute, "disconnect": AsyncMock()}.items():
            patcher = patch.object(assign_owner.db, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_assign_owner_only_changes_unowned_collections(self):
        self.assertEqual(await assign_owner.assign_owner("user_a"), 3)
        self.execute.assert_awaited_once_with(
            "UPDATE collections SET owner_id = $1 WHERE owner_id IS NULL;", "user_a")

    async def test_prints_how_many_changed(self):
        with redirect_stdout(io.StringIO()) as output:
            await assign_owner.main("user_a")
        self.assertIn("3", output.getvalue())

    async def test_name_clash_changes_nothing(self):
        # One statement changes every row or none
        error = asyncpg.UniqueViolationError("duplicate key")
        error.detail = "Key (owner_id, lower(name))=(user_a, sales) already exists."
        self.execute.side_effect = error
        with self.assertRaises(SystemExit) as raised:
            await assign_owner.main("user_a")
        self.assertIn("sales", str(raised.exception))
        self.execute.assert_awaited_once()

    async def test_other_ids_are_refused(self):
        for user_id in ("", "a@example.com", "guest_1", "user_"):
            with self.subTest(user_id), self.assertRaises(SystemExit):
                await assign_owner.main(user_id)
        self.execute.assert_not_called()


class SchemaTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_name_for_two_owners_is_allowed(self):
        with patch.object(schema.db, "execute", AsyncMock()) as execute, patch.object(schema, "ensure_roles", AsyncMock()):
            await schema.init_schema()
        # Only the schema: no Default collection is created
        [call] = execute.call_args_list
        sql = " ".join(call.args[0].split())
        self.assertNotIn("name TEXT UNIQUE", sql)
        self.assertIn("ALTER TABLE collections ADD COLUMN IF NOT EXISTS owner_id TEXT;", sql)
        self.assertIn("ALTER TABLE collections DROP CONSTRAINT IF EXISTS collections_name_key;", sql)
        self.assertIn("CREATE UNIQUE INDEX IF NOT EXISTS uq_collections_owner_name ON collections(owner_id, LOWER(name));", sql)


if __name__ == "__main__":
    unittest.main()
