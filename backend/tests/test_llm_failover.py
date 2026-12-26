"""Provider failover behavior of app.llm (no network: only the SDK clients are faked)."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from google.genai import errors
from pydantic import SecretStr

from app import llm

OVERLOADED = errors.ServerError(
    503, {"error": {"code": 503, "message": "This model is experiencing high demand.", "status": "UNAVAILABLE"}}
)
QUOTA = errors.ClientError(
    429, {"error": {"code": 429, "message": "Quota exceeded.", "status": "RESOURCE_EXHAUSTED"}}
)
BAD_KEY = errors.ClientError(
    400, {"error": {"code": 400, "message": "API key not valid.", "status": "INVALID_ARGUMENT"}}
)


def fake_gemini(error, tokens_before_error=()):
    async def generate_content(**_):
        raise error

    async def generate_content_stream(**_):
        async def chunks():
            for token in tokens_before_error:
                yield SimpleNamespace(text=token)
            raise error

        return chunks()

    models = SimpleNamespace(
        generate_content=generate_content, generate_content_stream=generate_content_stream
    )
    return lambda **_: SimpleNamespace(aio=SimpleNamespace(models=models))


def fake_groq(**_):
    async def create(stream=False, **_):
        if not stream:
            message = SimpleNamespace(content="groq answer")
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

        async def chunks():
            for token in ("groq ", "answer"):
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=token))])

        return chunks()

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


class LLMFailoverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings = SimpleNamespace(
            gemini_api_key=SecretStr("g"), gemini_model_name="gemini",
            groq_api_key=SecretStr("q"), groq_model_name="groq",
        )
        for patcher in (
            patch("app.llm.get_settings", return_value=settings),
            patch("groq.AsyncGroq", fake_groq),
            patch.object(llm, "record_ai_request", AsyncMock()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def stream(self, gemini):
        with patch("google.genai.Client", gemini):
            return "".join([token async for token in llm.stream_llm_response("hi")])

    async def generate(self, gemini):
        with patch("google.genai.Client", gemini):
            return await llm.generate_llm_text("hi")

    async def test_stream_uses_groq_when_gemini_is_overloaded(self):
        self.assertEqual(await self.stream(fake_gemini(OVERLOADED)), "groq answer")

    async def test_generate_uses_groq_when_gemini_is_overloaded(self):
        self.assertEqual(await self.generate(fake_gemini(OVERLOADED)), "groq answer")

    async def test_stream_uses_groq_on_quota_error(self):
        self.assertEqual(await self.stream(fake_gemini(QUOTA)), "groq answer")

    async def test_invalid_key_is_reported_instead_of_masked(self):
        with self.assertRaises(errors.ClientError):
            await self.generate(fake_gemini(BAD_KEY))

    async def test_overload_after_first_token_does_not_switch_provider(self):
        with self.assertRaises(errors.ServerError):
            await self.stream(fake_gemini(OVERLOADED, tokens_before_error=("partial",)))


if __name__ == "__main__":
    unittest.main()
