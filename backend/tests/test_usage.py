"""Limits protect the shared AI quota, and count real AI requests. Request sizes are bounded."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from fastapi import HTTPException
from fastapi.testclient import TestClient
from google.genai import errors
from pydantic import SecretStr

from app import llm
from app.api import chat, ingest
from app.core import usage
from app.core.config import get_settings
from app.core.database import db
from app.main import app
from app.models.chat import ChatMessage, ChatRequest, RoutingDecision
from app.services import insights, semantic_engine
from app.services.pdf_parser import ExtractedChunk
from tests.helpers import GUEST, OWNER, FakeCounts, fake_transaction, sign_in

COLLECTION_ID = "11111111-1111-1111-1111-111111111111"
SAFE_MESSAGE = "Something went wrong while answering. Please try again."
MY_QUESTIONS = f"questions:{OWNER.owner_id}"

LIMITS = {
    "questions_per_user_day": 50, "questions_per_guest": 3, "ai_requests_per_day": 450,
    "guest_ai_requests_per_day": 200, "ai_requests_per_minute": 12, "guest_uploads_per_day": 20,
    "documents_per_user": 50, "uploads_per_user_day": 50,
}


async def stream_of(*tokens):
    for token in tokens:
        if isinstance(token, Exception):
            raise token
        yield token


class UsageCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.usage = FakeCounts(self)
        self.settings(local_user_id=None, **LIMITS)  # the local .env may change them

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def settings(self, **values):
        for name, value in values.items():
            self.patch(get_settings(), name, value)


class ChatLimitTests(UsageCase):
    """The real endpoint, with the AI and the database replaced."""

    def setUp(self):
        super().setUp()
        self.client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)
        self.tokens = ["Fact."]
        self.get_collection = self.patch(chat, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION_ID)}))
        self.recent_history = self.patch(chat, "recent_history", AsyncMock(return_value=[]))
        self.patch(chat, "save_exchange", AsyncMock())
        decision = RoutingDecision(route="semantic", reason="test", standalone_query="test?")
        self.route_query = self.patch(chat, "route_query", AsyncMock(return_value=decision))
        self.patch(chat, "stream_semantic_rag", AsyncMock(side_effect=lambda *_: (stream_of(*self.tokens), [])))

    def ask(self, **body):
        return self.client.post("/chat", json={"query": "test?", "collection_id": COLLECTION_ID, **body})

    def assert_refused(self, response, code, message):
        self.assertEqual((response.status_code, response.json()), (429, {"detail": message, "code": code}))

    def test_user_daily_limit(self):
        self.settings(questions_per_user_day=2)
        self.assertEqual([self.ask().status_code for _ in range(2)], [200, 200])
        self.route_query.reset_mock()
        self.assert_refused(
            self.ask(), "user_questions",
            "You have used today's 2 questions. More are available after midnight Pacific time.")
        self.route_query.assert_not_called()  # a refused question must not use the AI quota
        self.assertEqual(self.usage.counts, {MY_QUESTIONS: 2})

    def test_question_is_refused_when_the_ai_limit_is_reached(self):
        message = "Weave has reached its AI limit for now. Please try again later."
        self.usage.counts["ai"] = 449
        self.assertEqual(self.ask().status_code, 200)
        self.usage.counts["ai"] = 450
        self.route_query.reset_mock()
        self.assert_refused(self.ask(), "ai_quota", message)
        self.route_query.assert_not_called()

    def test_refused_question_is_not_counted(self):
        self.usage.counts["ai"] = 450
        self.ask()
        self.assertNotIn(MY_QUESTIONS, self.usage.counts)

    def test_minute_limit_recovers_after_60_seconds(self):
        self.settings(ai_requests_per_minute=2)
        with patch.object(usage.time, "monotonic", return_value=1000.0) as clock:
            for _ in range(2):
                asyncio.run(usage.record_ai_request())
            self.assertEqual(self.ask().json()["code"], "ai_quota")
            clock.return_value = 1059.0
            self.assertEqual(self.ask().status_code, 429)
            clock.return_value = 1060.0
            self.assertEqual(self.ask().status_code, 200)

    def test_guest_question_limit(self):
        sign_in(self, GUEST)
        self.assertEqual([self.ask().status_code for _ in range(3)], [200, 200, 200])
        self.route_query.reset_mock()
        self.assert_refused(self.ask(), "guest_questions", "Sign up free to keep this chat and ask more.")
        self.route_query.assert_not_called()
        self.assertEqual(self.usage.counts, {})  # a guest has no daily limit of their own
        self.settings(questions_per_guest=0)
        self.assertEqual(self.ask().status_code, 200)

    def test_failed_guest_question_is_given_back(self):
        sign_in(self, GUEST)
        self.tokens = [RuntimeError("AI down")]
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.ask()
        self.assertEqual(self.usage.guest["questions_used"], 0)

    def test_failed_question_is_given_back(self):
        with self.subTest("before streaming"), self.assertLogs("uvicorn.error", level="ERROR"):
            self.route_query.side_effect = RuntimeError("AI down")
            self.assertEqual(self.ask().status_code, 500)
            self.assertEqual(self.usage.counts[MY_QUESTIONS], 0)
        self.route_query.side_effect = None
        with self.subTest("during streaming"), self.assertLogs("uvicorn.error", level="ERROR"):
            self.tokens = ["Half", RuntimeError("AI down")]
            self.assertIn("event: error", self.ask().text)
            self.assertEqual(self.usage.counts[MY_QUESTIONS], 0)

    def test_only_a_few_failed_questions_are_given_back(self):
        """Otherwise a question that always fails could be repeated until the shared AI quota is empty."""
        self.tokens = [RuntimeError("AI down")]
        for caller, used in [(OWNER, lambda: self.usage.counts[MY_QUESTIONS]),
                             (GUEST, lambda: self.usage.guest["questions_used"])]:
            with self.subTest(caller), self.assertLogs("uvicorn.error", level="ERROR"):
                sign_in(self, caller)
                for _ in range(usage.RETURNS_PER_DAY + 2):
                    self.ask()
                self.assertEqual(used(), 2)

    def test_empty_answer_is_a_failure_and_given_back(self):
        for tokens in ([], ["", " \n"]):
            with self.subTest(tokens), self.assertLogs("uvicorn.error", level="ERROR"):
                self.tokens = tokens
                self.assertIn(SAFE_MESSAGE, self.ask().text)
                self.assertEqual(self.usage.counts[MY_QUESTIONS], 0)

    def test_question_that_cannot_be_given_back_still_reports_the_failure(self):
        self.tokens = [RuntimeError("AI down")]
        self.patch(usage.db, "execute", AsyncMock(side_effect=RuntimeError("db down")))
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertIn(SAFE_MESSAGE, self.ask().text)

    async def test_closed_page_does_not_give_the_question_back(self):
        request = ChatRequest(query="test?", collection_id=COLLECTION_ID)
        stream = (await chat.chat_endpoint(request, OWNER)).body_iterator
        async for event in stream:
            if event["event"] == "token":
                break
        await stream.aclose()
        self.assertEqual(self.usage.counts[MY_QUESTIONS], 1)

    def test_unsaved_answer_is_not_given_back(self):
        chat.save_exchange.side_effect = RuntimeError("db down")
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertIn('"saved": false', self.ask().text)
        self.assertEqual(self.usage.counts[MY_QUESTIONS], 1)

    def test_invalid_question_is_not_counted(self):
        self.assertEqual(self.ask(query="   ").status_code, 400)
        self.assertEqual(self.usage.counts, {})

    def test_question_about_someone_elses_collection_is_not_counted(self):
        self.get_collection.side_effect = HTTPException(404, "Collection not found.")
        self.assertEqual(self.ask().status_code, 404)
        self.assertEqual(self.usage.counts, {})

    def test_question_over_1000_characters_returns_422(self):
        self.assertEqual(self.ask(query="x" * 1000).status_code, 200)
        self.assertEqual(self.ask(query="x" * 1001).status_code, 422)

    def test_history_over_6_messages_returns_422(self):
        message = {"role": "user", "content": "hello"}
        self.assertEqual(self.ask(history=[message] * 6).status_code, 200)
        self.assertEqual(self.ask(history=[message] * 7).status_code, 422)

    def test_failures_before_streaming_hide_the_details(self):
        counting = self.patch(chat, "claim_question", AsyncMock())
        failures = {
            "ownership": self.get_collection, "history": self.recent_history,
            "counting": counting, "routing": self.route_query,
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


class GuestClaimSqlTests(unittest.TestCase):
    def test_guest_limits_are_claimed_in_one_statement(self):
        """Parallel requests cannot exceed the limit, and an expired or claimed guest gets nothing."""
        for column, sql in [
            ("questions_used", usage.CLAIM_GUEST_QUESTION_SQL), ("uploads_used", usage.CLAIM_GUEST_UPLOAD_SQL),
        ]:
            with self.subTest(column):
                self.assertTrue(sql.strip().startswith(f"UPDATE guests SET {column} = {column} + 1"))
                for condition in (f"{column} < $2", "expires_at > NOW()", "claimed_by IS NULL", "RETURNING"):
                    self.assertIn(condition, sql)


class SettingTests(UsageCase):
    def test_default_limits(self):
        fields = type(get_settings()).model_fields
        self.assertEqual({name: fields[name].default for name in LIMITS}, LIMITS)

    async def test_zero_turns_a_limit_off(self):
        """The guest and document limits are tested the same way, next to the code that uses them."""
        self.usage.counts = {"ai": 10_000, "ai_guest": 10_000, MY_QUESTIONS: 10_000}
        for _ in range(100):
            usage.recent_requests.append(usage.time.monotonic())
        off = {"questions_per_user_day": 0, "ai_requests_per_day": 0, "ai_requests_per_minute": 0}
        self.settings(**off)
        await usage.claim_question(OWNER)
        for name in off:
            with self.subTest(name), patch.object(get_settings(), name, LIMITS[name]):
                with self.assertRaises(usage.LimitReached):
                    await usage.claim_question(OWNER)

    async def test_guests_have_a_smaller_ai_limit(self):
        self.usage.counts = {"ai": 200, "ai_guest": 200}
        with self.assertRaises(usage.LimitReached) as raised:
            await usage.reserve_ai_requests(GUEST)
        self.assertEqual(raised.exception.code, "ai_quota")
        await usage.reserve_ai_requests(OWNER)
        self.settings(guest_ai_requests_per_day=0)
        await usage.reserve_ai_requests(GUEST)


class ReservationTests(UsageCase):
    """Questions asked at the same time are counted before their AI requests are sent."""

    async def ask_together(self, count):
        results = await asyncio.gather(
            *[usage.claim_question(OWNER) for _ in range(count)], return_exceptions=True)
        for refused in (r for r in results if isinstance(r, Exception)):
            self.assertIsInstance(refused, usage.LimitReached)
            self.assertEqual(refused.code, "ai_quota")
        return [r for r in results if not isinstance(r, Exception)]

    async def test_minute_limit(self):
        self.assertEqual(len(await self.ask_together(40)), 3)  # 3 questions of up to 4 requests are 12

    async def test_daily_limit(self):
        self.settings(ai_requests_per_minute=0)
        self.usage.counts["ai"] = 442
        self.assertEqual(len(await self.ask_together(40)), 2)

    async def test_finished_question_makes_room(self):
        for reservation in await self.ask_together(3):
            with usage.counting_for(OWNER, reservation):
                await usage.record_ai_request()
            usage.release(reservation)
        self.assertEqual(len(await self.ask_together(40)), 3)  # 3 were sent, so 9 are left

    async def test_answer_that_was_never_read_makes_room_after_a_minute(self):
        with patch.object(usage.time, "monotonic", return_value=1000.0) as clock:
            await self.ask_together(3)
            clock.return_value = 1060.0
            self.assertEqual(len(await self.ask_together(1)), 1)

    async def test_refused_question_keeps_no_room(self):
        self.settings(questions_per_user_day=1)
        await usage.claim_question(OWNER)
        for _ in range(5):
            with self.assertRaises(usage.LimitReached) as raised:
                await usage.claim_question(OWNER)
            self.assertEqual(raised.exception.code, "user_questions")


SQL = 'SELECT COUNT(*) FROM "csv_doc_a"'
OVERLOADED = errors.ServerError(503, {"error": {"code": 503, "message": "High demand.", "status": "UNAVAILABLE"}})


class RealRequestTests(UsageCase):
    """The real pipeline down to the Gemini client, which answers with the given replies in order."""

    def setUp(self):
        super().setUp()
        self.replies = []
        self.csv_tables = []
        self.settings(gemini_api_key=SecretStr("g"), groq_api_key=SecretStr("q"))

        async def generate_content(**_):
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return SimpleNamespace(text=reply)

        async def generate_content_stream(**_):
            reply = await generate_content()
            return stream_of(reply)

        models = SimpleNamespace(generate_content=generate_content, generate_content_stream=generate_content_stream)
        self.patch(llm, "_stream_groq", lambda *_: stream_of("groq answer"))
        patcher = patch("google.genai.Client", lambda **_: SimpleNamespace(aio=SimpleNamespace(models=models)))
        patcher.start()
        self.addCleanup(patcher.stop)

        self.history = self.patch(chat, "recent_history", AsyncMock(return_value=[]))
        self.patch(chat, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION_ID)}))
        self.patch(chat, "save_exchange", AsyncMock())
        self.patch(db, "fetch_all", AsyncMock(side_effect=lambda *_: self.csv_tables))
        self.run_sql = self.patch(db, "fetch_all_readonly", AsyncMock(return_value=[{"count": 5}]))
        chunk = {"source_file": "f.pdf", "type": "pdf", "page_num": 1, "content": "Fact."}
        self.patch(semantic_engine, "retrieve_semantic_chunks", AsyncMock(return_value=([chunk], [])))

    async def ask(self, caller=OWNER):
        """Ask in one task, and read the answer in another, as the server may do."""
        request = ChatRequest(query="how many?", collection_id=COLLECTION_ID)

        async def start():
            return (await chat.chat_endpoint(request, caller)).body_iterator

        async def read(stream):
            return [(e["event"], json.loads(e["data"])) async for e in stream]

        stream = await asyncio.create_task(start())
        events = await asyncio.create_task(read(stream))
        self.assertEqual(events[-1][0], "done", events)
        self.assertEqual(self.replies, [])

    def add_csv(self):
        self.csv_tables = [{
            "table_name": "csv_doc_a", "document_id": UUID(int=2), "filename": "f.csv",
            "column_definitions": [{"name": "x", "original_name": "X", "data_type": "BIGINT"}],
        }]
        self.replies = ['{"route": "sql", "reason": "a count"}', SQL, SQL, "It is 5."]
        self.run_sql.side_effect = [RuntimeError("bad column"), [{"count": 5}]]  # so the SQL is repaired

    async def test_each_ai_request_is_counted_once(self):
        with self.subTest("PDF question"):
            self.replies = ["Fact [1]."]
            await self.ask()
            self.assertEqual(self.usage.counts["ai"], 1)
        with self.subTest("PDF follow-up"):
            self.history.return_value = [ChatMessage(role="user", content="And in 2024?")]
            self.replies = ['{"standalone_query": "how many in 2024?"}', "Fact [1]."]
            await self.ask()
            self.assertEqual(self.usage.counts["ai"], 1 + 2)
        with self.subTest("CSV question with a repair"):
            self.add_csv()
            await self.ask()
            self.assertEqual(self.usage.counts["ai"], 3 + 4)
        self.assertNotIn("ai_guest", self.usage.counts)
        self.assertEqual(len(usage.recent_requests), 7)

    async def test_every_way_to_end_a_question_frees_its_room(self):
        self.replies = ["Fact [1]."]
        await self.ask()
        request = ChatRequest(query="how many?", collection_id=COLLECTION_ID)
        with self.subTest("the page is closed"):
            self.replies = ["Fact [1]."]
            stream = (await chat.chat_endpoint(request, OWNER)).body_iterator
            async for event in stream:
                if event["event"] == "token":
                    break
            await stream.aclose()
        with self.subTest("routing fails"), self.assertLogs("uvicorn.error", level="ERROR"):
            self.patch(chat, "route_query", AsyncMock(side_effect=RuntimeError("AI down")))
            with self.assertRaises(HTTPException):
                await chat.chat_endpoint(request, OWNER)
        self.assertEqual(usage.reservations, set())

    async def test_refused_sql_uses_the_question(self):
        """It has used the AI, and anyone can repeat a question that leads to it."""
        self.add_csv()
        self.run_sql.side_effect = None
        self.replies = ['{"route": "sql", "reason": "a list"}', "SELECT * FROM pg_tables"]
        with self.assertLogs("uvicorn.error", level="WARNING"):
            await self.ask()
        self.run_sql.assert_not_called()
        self.assertEqual(self.usage.counts[MY_QUESTIONS], 1)

    async def test_pdf_metrics_are_skipped_at_the_daily_ai_limit(self):
        self.usage.counts["ai"] = 450
        save = self.patch(insights, "_replace_insights", AsyncMock())
        self.replies = ["[]"]
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertEqual(await insights.save_pdf_insights("d", "c", [ExtractedChunk(1, 0, "Sold 5.")]), 0)
        self.assertEqual((self.usage.counts["ai"], self.replies), (450, ["[]"]))  # nothing was sent
        save.assert_not_called()

    async def test_failover_to_groq_adds_nothing(self):
        self.replies = [OVERLOADED]
        with self.assertLogs("uvicorn.error", level="WARNING"):
            await self.ask()
        self.assertEqual(self.usage.counts["ai"], 1)

    async def test_guest_requests_count_towards_both_limits(self):
        with self.subTest("a question, including its streamed answer"):
            self.patch(chat, "claim_question", AsyncMock())
            self.add_csv()
            await self.ask(GUEST)
            self.assertEqual(self.usage.counts, {"ai": 4, "ai_guest": 4})
        with self.subTest("background processing"):
            self.patch(insights, "_replace_insights", AsyncMock())
            self.replies = ["[]"]
            with usage.counting_for(GUEST):
                job = asyncio.create_task(insights.save_pdf_insights("d", "c", [ExtractedChunk(1, 0, "Sold 5.")]))
            await job
            self.assertEqual(self.usage.counts, {"ai": 5, "ai_guest": 5})
        with self.subTest("a user's question afterwards"):
            self.replies = ["Fact."]
            self.csv_tables = []
            await self.ask(OWNER)
            self.assertEqual((self.usage.counts["ai"], self.usage.counts["ai_guest"]), (6, 5))

    async def test_counting_failure_does_not_stop_the_answer(self):
        self.patch(chat, "claim_question", AsyncMock())
        self.patch(usage, "db", Mock(execute=AsyncMock(side_effect=RuntimeError("db down"))))
        self.replies = ["Fact [1]."]
        with self.assertLogs("uvicorn.error", level="ERROR"):
            await self.ask()
        self.assertEqual(len(usage.recent_requests), 1)  # the minute limit still works


class UploadLimitTests(unittest.TestCase):
    def test_oversized_upload_returns_413(self):
        client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)
        conn, transaction = fake_transaction(fetchval=0, fetchrow={"id": UUID(int=2)})
        body = {"collection_id": COLLECTION_ID}
        with (
            patch.object(get_settings(), "max_upload_mb", 1),
            patch.object(ingest, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION_ID)})),
            patch.object(db, "transaction", transaction),
            patch.object(ingest.ingest_queue, "submit"),
        ):
            response = client.post("/upload", data=body, files={"file": ("big.csv", b"x" * (1024 * 1024 + 1))})
            self.assertEqual(response.status_code, 413)
            self.assertIn("1 MB", response.json()["detail"])
            conn.fetchrow.assert_not_called()
            # Exactly at the limit is accepted
            response = client.post("/upload", data=body, files={"file": ("ok.csv", b"x" * (1024 * 1024))})
            self.assertEqual(response.status_code, 202)


if __name__ == "__main__":
    unittest.main()
