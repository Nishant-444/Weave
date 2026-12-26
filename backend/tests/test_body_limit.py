"""A request that is too large is refused before it is read, because it would be held in memory."""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import db
from app.main import app
from tests.helpers import sign_in

ORIGIN = "http://localhost:5173"
MB = 1024 * 1024


class BodyLimitTests(unittest.TestCase):
    def setUp(self):
        # Without "with", TestClient skips startup, so no database or model is needed
        self.client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)
        patcher = patch.object(get_settings(), "max_upload_mb", 2)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_large_request_returns_413(self):
        for path, limit in [
            ("/chat", MB), ("/api/chat", MB), ("/collections", MB), ("/guest", MB), ("/upload/", MB),
            ("/upload", 3 * MB), ("/api/upload", 3 * MB),
        ]:
            with self.subTest(path):
                response = self.client.post(path, content=b"x" * (limit + 1), follow_redirects=False)
                self.assertEqual(response.status_code, 413)
                self.assertIn("too large", response.json()["detail"])
                # Another error, because the content is not valid, shows that it reached the app
                self.assertNotEqual(
                    self.client.post(path, content=b"x" * limit, follow_redirects=False).status_code, 413)

    def test_every_method_is_limited(self):
        for method in ("PUT", "PATCH", "DELETE", "GET"):
            with self.subTest(method):
                self.assertEqual(self.client.request(method, "/chat", content=b"x" * (MB + 1)).status_code, 413)

    def test_request_without_a_size_returns_413(self):
        def without_length():
            yield b"{}"

        for path in ("/chat", "/upload"):
            self.assertEqual(self.client.post(path, content=without_length()).status_code, 413)

    def test_request_without_a_body_is_allowed(self):
        """Browsers send no size with GET and DELETE."""
        with patch.object(db, "fetch_all", AsyncMock(return_value=[])):
            self.assertEqual(self.client.get("/collections").status_code, 200)
        self.assertEqual(self.client.delete("/document/nope").status_code, 400)

    def test_refusal_has_cors_headers(self):
        response = self.client.post("/chat", content=b"x" * (MB + 1), headers={"Origin": ORIGIN})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.headers.get("access-control-allow-origin"), ORIGIN)


if __name__ == "__main__":
    unittest.main()
