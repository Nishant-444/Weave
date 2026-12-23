"""The chat SSE stream must always tell the client when an engine fails."""
import json
import unittest
from unittest.mock import AsyncMock, patch

from app.api import chat
from app.models.chat import ChatRequest, RoutingDecision


class ChatErrorTests(unittest.IsolatedAsyncioTestCase):
    async def events_when_engine_fails(self, route, engine):
        decision = RoutingDecision(route=route, reason="test")
        with (
            patch.object(chat, "route_query", AsyncMock(return_value=decision)),
            patch.object(chat, engine, AsyncMock(side_effect=RuntimeError("engine down"))),
            self.assertLogs("uvicorn.error", level="ERROR"),
        ):
            response = await chat.chat_endpoint(ChatRequest(query="total revenue?"))
            events = []
            try:
                async for event in response.body_iterator:
                    events.append(event)
            except RuntimeError as exc:
                self.fail(f"stream died without an error event: {exc}")
        return events

    async def test_sql_engine_failure_sends_error_event(self):
        events = await self.events_when_engine_fails("sql", "stream_sql_aggregation")
        self.assertEqual([e["event"] for e in events], ["routing", "error"])
        self.assertEqual(json.loads(events[-1]["data"]), {"error": "engine down"})

    async def test_semantic_engine_failure_sends_error_event(self):
        events = await self.events_when_engine_fails("semantic", "stream_semantic_rag")
        self.assertEqual([e["event"] for e in events], ["routing", "error"])


if __name__ == "__main__":
    unittest.main()
