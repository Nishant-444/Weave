"""The chat SSE stream must always tell the client when an engine fails."""
import json
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from app.api import chat
from app.models.chat import ChatRequest, Citation, RoutingDecision
from tests.helpers import OWNER

COLLECTION_ID = "11111111-1111-1111-1111-111111111111"


class ChatErrorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name, mock in {
            "get_collection": AsyncMock(return_value={"id": UUID(COLLECTION_ID)}),
            "recent_history": AsyncMock(return_value=[]),
            "claim_question": AsyncMock(),
            "return_question": AsyncMock(),
            "save_exchange": AsyncMock(),
        }.items():
            patcher = patch.object(chat, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def events_when_engine_fails(self, route, engine):
        decision = RoutingDecision(route=route, reason="test", standalone_query="test?")
        with (
            patch.object(chat, "route_query", AsyncMock(return_value=decision)),
            patch.object(chat, engine, AsyncMock(side_effect=RuntimeError("engine down"))),
            self.assertLogs("uvicorn.error", level="ERROR") as logs,
        ):
            response = await chat.chat_endpoint(ChatRequest(query="total revenue?", collection_id=COLLECTION_ID), OWNER)
            events = []
            try:
                async for event in response.body_iterator:
                    events.append(event)
            except RuntimeError as exc:
                self.fail(f"stream died without an error event: {exc}")
        self.assertIn("engine down", "\n".join(logs.output))
        self.assertNotIn("engine down", json.dumps(events))
        return events

    async def test_sql_engine_failure_sends_error_event(self):
        events = await self.events_when_engine_fails("sql", "stream_sql_aggregation")
        self.assertEqual([e["event"] for e in events], ["routing", "error"])
        self.assertEqual(json.loads(events[-1]["data"]), {"error": "Something went wrong while answering. Please try again."})

    async def test_semantic_engine_failure_sends_error_event(self):
        events = await self.events_when_engine_fails("semantic", "stream_semantic_rag")
        self.assertEqual([e["event"] for e in events], ["routing", "error"])

    async def test_uncited_sources_are_not_sent(self):
        async def tokens():
            yield "Fact ["
            yield "2]."

        sources = [
            Citation(id=i, document_id="d", source_file="f.pdf", type="pdf", page_num=i, snippet="s")
            for i in (1, 2, 3)
        ]
        decision = RoutingDecision(route="semantic", reason="test", standalone_query="test?")
        with (
            patch.object(chat, "route_query", AsyncMock(return_value=decision)),
            patch.object(chat, "stream_semantic_rag", AsyncMock(return_value=(tokens(), sources))),
        ):
            response = await chat.chat_endpoint(ChatRequest(query="fact?", collection_id=COLLECTION_ID), OWNER)
            events = [event async for event in response.body_iterator]
        sent = next(json.loads(e["data"]) for e in events if e["event"] == "citations")
        self.assertEqual([c["id"] for c in sent["citations"]], [2])


if __name__ == "__main__":
    unittest.main()
