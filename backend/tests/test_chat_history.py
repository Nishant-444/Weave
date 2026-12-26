"""Finished answers are saved with their question, and follow-ups use the saved messages."""
import asyncio
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi.testclient import TestClient

from app.api import chat
from app.core.config import get_settings
from app.core.database import db
from app.main import app
from app.models.chat import ChatMessage, ChatRequest, Citation, RoutingDecision
from app.services import chat_history
from tests.helpers import OTHER, OWNER, sign_in

COLLECTION = "11111111-1111-1111-1111-111111111111"
MESSAGES = f"/collections/{COLLECTION}/messages"
CREATED = datetime(2026, 12, 26, 9, 30, tzinfo=timezone.utc)


def source(number):
    return Citation(id=number, document_id="d", source_file="f.pdf", type="pdf", page_num=number, snippet=f"text {number}")


def row(role, content, **values):
    """A row of the messages table, as asyncpg returns it: JSONB arrives as text."""
    return {
        "id": UUID(int=1), "role": role, "content": content, "route": None, "route_reason": None,
        "searched_for": None, "citations": "[]", "created_at": CREATED, **values,
    }


class ChatCase(unittest.IsolatedAsyncioTestCase):
    """A real chat endpoint, with the AI and the database replaced."""

    def setUp(self):
        self.tokens = ["Fact ", "[2]."]
        self.route_query = AsyncMock(side_effect=self.decide)
        self.fetch_all = AsyncMock(return_value=[])
        self.execute = AsyncMock(return_value="INSERT 0 2")
        self.standalone_query = None  # the rewritten question, when it differs
        for target, name, mock in [
            (chat, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION)})),
            (chat, "claim_question", AsyncMock()),
            (chat, "return_question", AsyncMock()),
            (chat, "route_query", self.route_query),
            (chat, "stream_semantic_rag", AsyncMock(side_effect=self.answer)),
            (db, "fetch_all", self.fetch_all),
            (db, "execute", self.execute),
            (get_settings(), "local_user_id", None),  # the local .env may set it
        ]:
            self.patch(target, name, mock)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def decide(self, query, *_):
        return RoutingDecision(route="semantic", reason="about text", standalone_query=self.standalone_query or query)

    async def answer(self, *_):
        async def stream():
            for token in self.tokens:
                if isinstance(token, Exception):
                    raise token
                yield token
        return stream(), [source(1), source(2)]

    async def start(self, **body):
        request = ChatRequest(query="fact?", collection_id=COLLECTION, **body)
        return (await chat.chat_endpoint(request, OWNER)).body_iterator

    async def ask(self, **body):
        return [(e["event"], json.loads(e["data"])) async for e in await self.start(**body)]


class SaveTests(ChatCase):
    async def test_finished_answer_is_saved_with_its_question(self):
        events = await self.ask()
        self.assertEqual(events[-1], ("done", {"status": "completed", "route": "semantic", "saved": True}))

        # One statement, so both are saved or neither is
        [call] = self.execute.await_args_list
        sql, collection_id, owner_id, question, answer, route, reason, searched_for, citations = call.args
        self.assertIn("INSERT INTO messages", sql)
        self.assertLess(sql.index("'user'"), sql.index("'assistant'"))
        self.assertEqual((collection_id, owner_id), (UUID(COLLECTION), OWNER.owner_id))
        self.assertEqual((question, answer), ("fact?", "Fact [2]."))
        self.assertEqual((route, reason, searched_for), ("semantic", "about text", None))
        self.assertEqual([(c["id"], c["snippet"]) for c in json.loads(citations)], [(2, "text 2")])

    async def test_rewritten_question_is_saved(self):
        self.standalone_query = "fact about bicycles?"
        await self.ask()
        self.assertIn("fact about bicycles?", self.execute.await_args.args)
        self.assertIn("fact?", self.execute.await_args.args)

    async def test_failed_answer_is_not_saved(self):
        self.tokens = ["Half", RuntimeError("AI down")]
        with self.assertLogs("uvicorn.error", level="ERROR"):
            events = await self.ask()
        self.assertEqual(events[-1][0], "error")
        self.execute.assert_not_called()

    async def test_empty_answer_is_not_saved(self):
        for tokens in ([], ["", " \n"]):
            with self.subTest(tokens=tokens), self.assertLogs("uvicorn.error", level="ERROR"):
                self.tokens = tokens
                events = await self.ask()
                self.assertEqual(events[-1][0], "error")
                self.execute.assert_not_called()

    async def test_closed_page_saves_nothing(self):
        stream = await self.start()
        async for event in stream:
            if event["event"] == "token":
                break
        await stream.aclose()
        self.execute.assert_not_called()

    async def test_save_failure_still_finishes_the_answer(self):
        self.execute.side_effect = RuntimeError("db.internal refused")
        with self.assertLogs("uvicorn.error", level="ERROR") as logs:
            events = await self.ask()
        self.assertEqual([name for name, _ in events[-2:]], ["citations", "done"])
        self.assertIs(events[-1][1]["saved"], False)
        self.assertIn("db.internal refused", "\n".join(logs.output))
        self.assertNotIn("db.internal", json.dumps(events))

    async def test_page_closed_while_saving_does_not_lose_the_answer(self):
        database_answers, finished = asyncio.Event(), asyncio.Event()

        async def slow_save(*_):
            await database_answers.wait()
            finished.set()

        self.execute.side_effect = slow_save
        stream = await self.start()
        async for event in stream:
            if event["event"] == "citations":
                break
        waiting_for_done = asyncio.create_task(anext(stream))
        await asyncio.sleep(0.01)
        waiting_for_done.cancel()  # what the server does when the page is closed
        await asyncio.wait([waiting_for_done])
        database_answers.set()
        await asyncio.wait_for(finished.wait(), 1)

    async def test_database_that_stops_responding_does_not_hold_the_answer(self):
        self.patch(chat, "SAVE_TIMEOUT_SECONDS", 0.01)

        async def never_answers(*_):
            await asyncio.sleep(5)

        self.execute.side_effect = never_answers
        with self.assertLogs("uvicorn.error", level="ERROR") as logs:
            events = await asyncio.wait_for(self.ask(), 1)
        self.assertEqual((events[-1][0], events[-1][1]["saved"]), ("done", False))
        self.assertIn("TimeoutError", "\n".join(logs.output))


class HistoryTests(ChatCase):
    def history_used(self):
        return self.route_query.await_args.args[2]

    async def test_history_comes_from_saved_messages(self):
        self.fetch_all.return_value = [row("assistant", "It is 5."), row("user", "How many?")]  # newest first
        events = await self.ask(history=[{"role": "user", "content": "made up by the page"}])
        self.assertEqual(self.history_used(), [
            ChatMessage(role="user", content="How many?"), ChatMessage(role="assistant", content="It is 5."),
        ])
        self.assertEqual(self.fetch_all.await_args.args[1:], (UUID(COLLECTION), OWNER.owner_id, 6))
        self.assertIs(events[-1][1]["saved"], True)

    async def test_local_mode_uses_history_from_the_request(self):
        self.patch(get_settings(), "local_user_id", OWNER.owner_id)
        for history in ([], [{"role": "user", "content": "How many?"}]):
            with self.subTest(history=history):
                events = await self.ask(history=history)
                self.assertEqual([m.model_dump() for m in self.history_used()], history)
                self.assertIs(events[-1][1]["saved"], False)
        self.fetch_all.assert_not_called()
        self.execute.assert_not_called()

    async def test_local_mode_without_history_works_like_an_account(self):
        self.patch(get_settings(), "local_user_id", OWNER.owner_id)
        self.fetch_all.return_value = [row("user", "How many?")]
        events = await self.ask()
        self.assertEqual(self.history_used(), [ChatMessage(role="user", content="How many?")])
        self.assertIs(events[-1][1]["saved"], True)

    async def test_unreadable_history_uses_no_question(self):
        self.fetch_all.side_effect = RuntimeError("db down")
        with self.assertLogs("uvicorn.error", level="ERROR"), self.assertRaises(chat.HTTPException) as raised:
            await self.ask()
        self.assertEqual(raised.exception.status_code, 500)
        chat.claim_question.assert_not_called()


class QueryTests(ChatCase):
    async def test_messages_are_read_by_collection_and_owner(self):
        collection_id = UUID(COLLECTION)
        await chat_history.load_messages(collection_id, OWNER.owner_id)
        await chat_history.recent_history(collection_id, OWNER.owner_id)
        await chat_history.clear_messages(collection_id, OWNER.owner_id)
        for call in [*self.fetch_all.await_args_list, *self.execute.await_args_list]:
            with self.subTest(call.args[0]):
                self.assertIn("WHERE collection_id = $1 AND owner_id = $2", call.args[0])
                self.assertEqual(call.args[1:3], (collection_id, OWNER.owner_id))
        self.assertIn("DELETE FROM messages", self.execute.await_args.args[0])

    async def test_messages_are_ordered_by_position(self):
        # A question and its answer have the same created_at
        await chat_history.load_messages(UUID(COLLECTION), OWNER.owner_id)
        self.assertIn("ORDER BY position;", self.fetch_all.await_args.args[0])
        await chat_history.recent_history(UUID(COLLECTION), OWNER.owner_id)
        self.assertIn("ORDER BY position DESC LIMIT $3", self.fetch_all.await_args.args[0])


class EndpointTests(ChatCase):
    def setUp(self):
        super().setUp()
        self.client = TestClient(app, raise_server_exceptions=False)
        self.fetch_one = AsyncMock(side_effect=lambda sql, row_id, owner: {"id": row_id} if owner == OWNER.owner_id else None)
        self.patch(db, "fetch_one", self.fetch_one)

    def test_saved_chat_is_returned(self):
        sign_in(self)
        self.fetch_all.return_value = [
            row("user", "and in 2024?"),
            row("assistant", "Fact [2].", route="semantic", route_reason="about text",
                searched_for="fact in 2024?", citations=source(2).model_dump_json().join("[]")),
        ]
        response = self.client.get(MESSAGES)
        self.assertEqual(response.status_code, 200)
        question, answer = response.json()
        self.assertEqual((question["role"], question["content"], question["citations"]), ("user", "and in 2024?", []))
        self.assertEqual(answer, {
            "id": str(UUID(int=1)), "role": "assistant", "content": "Fact [2].", "route": "semantic",
            "route_reason": "about text", "searched_for": "fact in 2024?", "created_at": "2026-12-26T09:30:00Z",
            "citations": [{
                "id": 2, "document_id": "d", "source_file": "f.pdf", "type": "pdf", "page_num": 2,
                "char_offset": None, "snippet": "text 2", "sql_query": None,
            }],
        })

    def test_chat_can_be_cleared(self):
        sign_in(self)
        self.assertEqual(self.client.delete(MESSAGES).status_code, 204)
        self.execute.assert_awaited_once()

    def test_someone_elses_chat_returns_404(self):
        sign_in(self, OTHER)
        for method in ("GET", "DELETE"):
            with self.subTest(method):
                response = self.client.request(method, MESSAGES)
                self.assertEqual((response.status_code, response.json()["detail"]), (404, "Collection not found."))
        self.fetch_all.assert_not_called()
        self.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
