import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import HTTPException

from app.api import insights
from tests.helpers import OWNER

COLLECTION_ID = "11111111-1111-1111-1111-111111111111"
DOCUMENT_ID = "22222222-2222-2222-2222-222222222222"


class InsightsApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_insights_for_collection(self):
        row = {
            "document_id": UUID(DOCUMENT_ID), "source_file": "report.pdf", "type": "pdf",
            "metric": "Revenue", "value": "$4.2 million", "page_num": 4,
            "snippet": "Revenue grew to $4.2 million.", "sql_query": None,
        }
        with (
            patch.object(insights.db, "fetch_one", AsyncMock(return_value={"id": UUID(COLLECTION_ID)})),
            patch.object(insights.db, "fetch_all", AsyncMock(return_value=[row])) as fetch,
        ):
            result = await insights.list_insights(collection_id=COLLECTION_ID, caller=OWNER)
        self.assertEqual([i.model_dump() for i in result], [{**row, "document_id": DOCUMENT_ID}])
        self.assertEqual(fetch.call_args.args[1:], (UUID(COLLECTION_ID),))

    async def test_invalid_collection_id_returns_400(self):
        with (
            patch.object(insights.db, "fetch_all", AsyncMock()) as fetch,
            self.assertRaises(HTTPException) as raised,
        ):
            await insights.list_insights(collection_id="nope", caller=OWNER)
        self.assertEqual(raised.exception.status_code, 400)
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
