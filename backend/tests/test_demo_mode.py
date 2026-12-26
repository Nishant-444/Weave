"""Demo mode must block every change, including calls made directly to the API."""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import db
from app.main import app
from tests.helpers import sign_in

ORIGIN = "http://localhost:5173"
SOME_ID = "00000000-0000-0000-0000-000000000000"
CHANGES = [
    ("POST", "/upload"),
    ("POST", "/collections"),
    ("DELETE", f"/document/{SOME_ID}"),
    ("DELETE", f"/collections/{SOME_ID}"),
]


class DemoModeTests(unittest.TestCase):
    def setUp(self):
        # Without "with", TestClient skips startup, so no database or model is needed
        self.client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)

    def demo_mode(self, enabled):
        patcher = patch.object(get_settings(), "demo_mode", enabled)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_changes_are_blocked(self):
        self.demo_mode(True)
        for method, path in CHANGES:
            for prefix in ("", "/api"):
                with self.subTest(method=method, path=prefix + path):
                    response = self.client.request(method, prefix + path)
                    self.assertEqual(response.status_code, 403)
                    self.assertIn("read-only", response.json()["detail"])

    def test_unknown_post_is_blocked_by_default(self):
        self.demo_mode(True)
        for path in ("/some-new-endpoint", "/chat/extra", "/api/api/chat"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path).status_code, 403)

    def test_blocked_response_has_cors_headers(self):
        self.demo_mode(True)
        response = self.client.post("/upload", headers={"Origin": ORIGIN})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.headers.get("access-control-allow-origin"), ORIGIN)

    def test_chat_is_not_blocked(self):
        self.demo_mode(True)
        for path in ("/chat", "/api/chat"):
            with self.subTest(path=path):
                # The empty body fails validation, which shows the request reached the endpoint
                self.assertEqual(self.client.post(path, json={}).status_code, 422)

    def test_huge_question_is_refused_before_it_is_read(self):
        # The whole body would otherwise be held in memory before any other limit applies
        self.demo_mode(True)

        def without_length():
            yield b"{}"

        for name, body in {"too large": b"x" * (1024 * 1024 + 1), "unknown size": without_length()}.items():
            with self.subTest(name):
                self.assertEqual(self.client.post("/chat", content=body).status_code, 413)

    def test_reading_is_not_blocked(self):
        self.demo_mode(True)
        with patch.object(db, "fetch_all", AsyncMock(return_value=[])):
            self.assertEqual(self.client.get("/collections").status_code, 200)
        self.assertNotEqual(self.client.head("/").status_code, 403)
        preflight = self.client.options(
            "/chat", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"}
        )
        self.assertEqual(preflight.status_code, 200)

    def test_nothing_is_blocked_when_off(self):
        self.demo_mode(False)
        with (
            patch.object(db, "fetch_one", AsyncMock(return_value=None)),
            patch.object(db, "execute", AsyncMock(return_value="DELETE 0")),
        ):
            for method, path in CHANGES:
                with self.subTest(method=method, path=path):
                    self.assertNotEqual(self.client.request(method, path).status_code, 403)

    def test_health_reports_demo_mode(self):
        with patch.object(db, "check_health", AsyncMock(return_value={"status": "connected"})):
            for enabled in (True, False):
                with self.subTest(enabled=enabled), patch.object(get_settings(), "demo_mode", enabled):
                    self.assertIs(self.client.get("/health").json()["demo_mode"], enabled)


class DefaultTests(unittest.TestCase):
    def test_demo_mode_is_off_by_default(self):
        self.assertIs(type(get_settings()).model_fields["demo_mode"].default, False)

    def test_database_password_is_not_printed_with_settings(self):
        self.assertNotIn("database_url", repr(get_settings()))


if __name__ == "__main__":
    unittest.main()
