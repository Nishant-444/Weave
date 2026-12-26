import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from app.api import collections
from tests.helpers import OWNER, fake_transaction

COLLECTION_ID = "11111111-1111-1111-1111-111111111111"


class DeleteCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def delete(self, name, tables=()):
        """Delete a collection from a fake database, and return the statements that were run."""
        conn, transaction = fake_transaction(fetch=[{"table_name": t} for t in tables])
        with (
            patch.object(collections.db, "fetch_one", AsyncMock(
                return_value={"id": UUID(COLLECTION_ID), "name": name, "is_sample": False})),
            patch.object(collections.db, "transaction", transaction),
        ):
            await collections.delete_collection(collection_id=COLLECTION_ID, caller=OWNER)
        self.table_query = conn.fetch.call_args.args[0]
        return [call.args for call in conn.execute.call_args_list]

    async def test_deleting_a_collection_drops_its_role(self):
        statements = await self.delete("Sales", tables=["csv_doc_a", "csv_doc_b"])
        self.assertEqual(statements, [
            # A CSV being registered at the same moment waits for this lock
            ("SELECT 1 FROM collections WHERE id = $1 FOR UPDATE;", UUID(COLLECTION_ID)),
            ('DROP TABLE IF EXISTS "csv_doc_a";',),
            ('DROP TABLE IF EXISTS "csv_doc_b";',),
            ('DROP ROLE IF EXISTS "weave_c_11111111111111111111111111111111";',),
            ("DELETE FROM collections WHERE id = $1;", UUID(COLLECTION_ID)),
        ])

    async def test_tables_that_were_never_registered_are_dropped_too(self):
        """A restart while a CSV is loading leaves its table out of csv_tables."""
        await self.delete("Sales")
        self.assertIn("FROM csv_tables WHERE collection_id = $1", self.table_query)
        self.assertIn("UNION SELECT 'csv_doc_' || replace(id::text, '-', '') FROM documents", self.table_query)

    async def test_any_owned_collection_can_be_deleted(self):
        statements = await self.delete("Default")
        self.assertEqual(statements[-1], ("DELETE FROM collections WHERE id = $1;", UUID(COLLECTION_ID)))


if __name__ == "__main__":
    unittest.main()
