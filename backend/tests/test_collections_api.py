import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from fastapi import HTTPException

from app.api import collections

COLLECTION_ID = "11111111-1111-1111-1111-111111111111"


class DeleteCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def delete(self, collection, tables=()):
        """Delete a collection from a fake database, and return the statements that changed data."""
        self.conn = Mock(
            fetchrow=AsyncMock(return_value=collection),
            fetch=AsyncMock(return_value=[{"table_name": t} for t in tables]),
            execute=AsyncMock(),
        )

        @asynccontextmanager
        async def transaction():
            yield self.conn

        with patch.object(collections.db, "transaction", transaction):
            await collections.delete_collection(collection_id=COLLECTION_ID)
        return [call.args for call in self.conn.execute.call_args_list]

    async def test_deleting_a_collection_drops_its_role(self):
        statements = await self.delete({"name": "Sales"}, tables=["csv_doc_a", "csv_doc_b"])
        self.assertEqual(statements, [
            ('DROP TABLE IF EXISTS "csv_doc_a";',),
            ('DROP TABLE IF EXISTS "csv_doc_b";',),
            ('DROP ROLE IF EXISTS "weave_c_11111111111111111111111111111111";',),
            ("DELETE FROM collections WHERE id = $1;", UUID(COLLECTION_ID)),
        ])

    async def test_default_collection_returns_400(self):
        with self.assertRaises(HTTPException) as raised:
            await self.delete({"name": "Default"})
        self.assertEqual(raised.exception.status_code, 400)
        self.conn.execute.assert_not_called()

    async def test_unknown_collection_returns_404(self):
        with self.assertRaises(HTTPException) as raised:
            await self.delete(None)
        self.assertEqual(raised.exception.status_code, 404)
        self.conn.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
