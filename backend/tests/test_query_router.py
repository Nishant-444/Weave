import json
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from app.api import chat
from app.models.chat import ChatMessage, ChatRequest
from app.services import query_router
from tests.helpers import OWNER

COLLECTION = UUID("11111111-1111-1111-1111-111111111111")
CSV_TABLES = [{
    "table_name": "csv_doc_1",
    "column_definitions": [{"name": "revenue", "data_type": "NUMERIC"}],
}]
HISTORY = [
    ChatMessage(role="user", content="What was the revenue in 2023?"),
    ChatMessage(role="assistant", content="Revenue in 2023 was 5 million [1]."),
]
REWRITTEN = "What was the revenue in 2024?"


def reply(route="sql", **fields):
    return json.dumps({"route": route, "reason": "test", "target_tables": [], **fields})


class RouteQueryTests(unittest.IsolatedAsyncioTestCase):
    async def route(self, query, history=None, tables=CSV_TABLES, llm=None):
        """Route a question. llm is the reply from the LLM, or an exception it raises."""
        self.llm = AsyncMock(side_effect=[llm])
        with (
            patch.object(query_router.db, "fetch_all", AsyncMock(return_value=tables)),
            patch.object(query_router, "generate_llm_text", self.llm),
        ):
            return await query_router.route_query(query, COLLECTION, history)

    async def test_follow_up_is_rewritten(self):
        for tables, llm_route, engine in [
            (CSV_TABLES, "sql", "stream_sql_aggregation"),
            # With no CSV there is nothing to run SQL on, whatever the LLM says
            ([], "sql", "stream_semantic_rag"),
        ]:
            with self.subTest(engine=engine):
                async def tokens():
                    yield "6 million"

                answer = AsyncMock(return_value=(tokens(), []))
                with (
                    patch.object(query_router.db, "fetch_all", AsyncMock(return_value=tables)),
                    patch.object(
                        query_router, "generate_llm_text",
                        AsyncMock(return_value=reply(llm_route, standalone_query=f" {REWRITTEN} ")),
                    ),
                    patch.object(chat, engine, answer),
                    patch.object(chat, "get_collection", AsyncMock(return_value={"id": COLLECTION})),
                    patch.object(chat, "recent_history", AsyncMock(return_value=HISTORY)),
                    patch.object(chat, "claim_question", AsyncMock()),
                    patch.object(chat, "save_exchange", AsyncMock()),
                ):
                    response = await chat.chat_endpoint(
                        ChatRequest(query="and in 2024?", collection_id=str(COLLECTION)), OWNER
                    )
                    events = [event async for event in response.body_iterator]
                answer.assert_awaited_once_with(REWRITTEN, COLLECTION)
                self.assertEqual(json.loads(events[0]["data"])["standalone_query"], REWRITTEN)

    async def test_failed_rewrite_uses_original_query(self):
        for tables in (CSV_TABLES, []):
            for llm in (RuntimeError("LLM down"), "not JSON", "[]"):
                with self.subTest(tables=bool(tables), llm=llm):
                    with self.assertLogs("uvicorn.error", level="WARNING"):
                        decision = await self.route("and in 2024?", HISTORY, tables, llm)
                    self.assertEqual(decision.standalone_query, "and in 2024?")
                    self.assertEqual(decision.route, "semantic")

    async def test_blank_rewrite_uses_original_query(self):
        for fields in ({}, {"standalone_query": "  "}, {"standalone_query": None}, {"standalone_query": 5}):
            with self.subTest(fields=fields):
                decision = await self.route("and in 2024?", HISTORY, llm=reply(**fields))
                self.assertEqual(decision.standalone_query, "and in 2024?")
                self.assertEqual(decision.route, "sql")

    async def test_question_without_history_is_never_changed(self):
        decision = await self.route("total revenue?", llm=reply(standalone_query="Something else?"))
        self.assertEqual(decision.standalone_query, "total revenue?")
        self.assertEqual(decision.route, "sql")

    async def test_pdf_only_without_history_makes_no_llm_request(self):
        for history in (None, []):
            decision = await self.route("Who wrote it?", history, tables=[])
            self.llm.assert_not_awaited()
            self.assertEqual((decision.route, decision.standalone_query), ("semantic", "Who wrote it?"))

    async def test_history_is_trimmed(self):
        history = [ChatMessage(role="user", content=f"<message {n}>" + "x" * 2000) for n in range(8)]
        await self.route("and in 2024?", history, llm=reply(standalone_query=REWRITTEN))
        prompt = self.llm.await_args.args[0]
        self.assertNotIn("<message 1>", prompt)
        for n in range(2, 8):
            self.assertIn(f"<message {n}>", prompt)
        self.assertIn("x" * (1000 - len("<message 7>")), prompt)
        self.assertNotIn("x" * (1001 - len("<message 7>")), prompt)


if __name__ == "__main__":
    unittest.main()
