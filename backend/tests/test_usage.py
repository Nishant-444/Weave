"""The demo's question limits protect the shared AI quota, and request sizes are bounded."""
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import chat, ingest
from app.core import usage
from app.core.config import get_settings
from app.core.database import db
from app.main import app
from app.models.chat import RoutingDecision
from tests.helpers import sign_in

COLLECTION_ID = "11111111-1111-1111-1111-111111111111"

LIMIT_MESSAGE = "The demo has reached its question limit. Please try again later."
SAFE_MESSAGE = "Something went wrong while answering. Please try again."


async def no_tokens():
    return
    yield


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)
        self.get_collection = self.patch(chat, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION_ID)}))
        self.recent_history = self.patch(chat, "recent_history", AsyncMock(return_value=[]))
        usage.recent_requests.clear()
        self.addCleanup(usage.recent_requests.clear)
        decision = RoutingDecision(route="semantic", reason="test", standalone_query="test?")
        self.route_query = self.patch(chat, "route_query", AsyncMock(return_value=decision))
        self.patch(chat, "stream_semantic_rag", AsyncMock(side_effect=lambda *_: (no_tokens(), [])))
        # The database returns the new count, or nothing once the limit is reached
        self.fetch_val = self.patch(db, "fetch_val", AsyncMock(return_value=1))
        self.settings(demo_mode=True)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def settings(self, **values):
        for name, value in values.items():
            self.patch(get_settings(), name, value)

    def ask(self, **body):
        return self.client.post("/chat", json={"query": "test?", "collection_id": COLLECTION_ID, **body})

    def test_daily_limit_returns_429(self):
        self.assertEqual(self.ask().status_code, 200)
        self.fetch_val.return_value = None
        self.route_query.reset_mock()
        response = self.ask()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["detail"], LIMIT_MESSAGE)
        self.route_query.assert_not_called()  # a refused question must not use the AI quota

    def test_daily_limit_setting_is_used(self):
        self.settings(chat_daily_limit=7)
        self.ask()
        self.assertEqual(self.fetch_val.await_args.args[1:], (7,))

    def test_minute_limit_returns_429(self):
        self.settings(chat_minute_limit=2)
        with patch.object(usage.time, "monotonic", return_value=1000.0) as clock:
            self.assertEqual([self.ask().status_code for _ in range(3)], [200, 200, 429])
            self.assertEqual(self.fetch_val.await_count, 2)  # refused ones do not use up the day
            clock.return_value = 1060.0
            self.assertEqual(self.ask().status_code, 200)

    def test_limits_apply_only_in_demo_mode(self):
        self.settings(demo_mode=False, chat_minute_limit=1)
        self.fetch_val.return_value = None
        self.assertEqual([self.ask().status_code for _ in range(3)], [200, 200, 200])
        self.fetch_val.assert_not_called()

    def test_invalid_question_is_not_counted(self):
        self.assertEqual(self.ask(query="   ").status_code, 400)
        self.fetch_val.assert_not_called()

    def test_question_about_someone_elses_collection_is_not_counted(self):
        self.get_collection.side_effect = HTTPException(404, "Collection not found.")
        self.assertEqual(self.ask().status_code, 404)
        self.fetch_val.assert_not_called()

    def test_question_over_1000_characters_returns_422(self):
        self.assertEqual(self.ask(query="x" * 1000).status_code, 200)
        self.assertEqual(self.ask(query="x" * 1001).status_code, 422)

    def test_history_over_6_messages_returns_422(self):
        message = {"role": "user", "content": "hello"}
        self.assertEqual(self.ask(history=[message] * 6).status_code, 200)
        self.assertEqual(self.ask(history=[message] * 7).status_code, 422)

    def test_failures_before_streaming_hide_the_details(self):
        failures = {
            "ownership": self.get_collection, "history": self.recent_history,
            "counting": self.fetch_val, "routing": self.route_query,
        }
        for name, mock in failures.items():
            with self.subTest(name), self.assertLogs("uvicorn.error", level="ERROR") as logs:
                mock.side_effect = RuntimeError("db.internal refused")
                response = self.client.post(
                    "/chat",
                    json={"query": "test?", "collection_id": COLLECTION_ID},
                    headers={"Origin": "http://localhost:5173"},
                )
                mock.side_effect = None
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.json()["detail"], SAFE_MESSAGE)
                # Without this header the browser hides the message from the page
                self.assertIn("access-control-allow-origin", response.headers)
                self.assertIn("db.internal refused", "\n".join(logs.output))


class UploadLimitTests(unittest.TestCase):
    def test_oversized_upload_returns_413(self):
        client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)
        insert = AsyncMock(return_value=None)
        body = {"collection_id": COLLECTION_ID}
        with (
            patch.object(get_settings(), "max_upload_mb", 1),
            patch.object(ingest, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION_ID)})),
            patch.object(db, "fetch_one", insert),
        ):
            response = client.post("/upload", data=body, files={"file": ("big.csv", b"x" * (1024 * 1024 + 1))})
            self.assertEqual(response.status_code, 413)
            self.assertIn("1 MB", response.json()["detail"])
            insert.assert_not_called()
            # Exactly at the limit is accepted, so it goes on to the database
            client.post("/upload", data=body, files={"file": ("ok.csv", b"x" * (1024 * 1024))})
            insert.assert_called()


if __name__ == "__main__":
    unittest.main()
