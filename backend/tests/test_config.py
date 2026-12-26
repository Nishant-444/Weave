"""Settings as they are typed into a hosting dashboard."""
import os
import unittest
from unittest.mock import patch

from app.core.config import Settings, get_settings


class SecretTests(unittest.TestCase):
    def test_database_password_is_not_printed_with_settings(self):
        self.assertNotIn("database_url", repr(get_settings()))


class CorsOriginsTests(unittest.TestCase):
    def origins(self, value):
        with patch.dict(os.environ, {"CORS_ORIGINS": value}):
            return Settings().cors_origins

    def test_plain_address(self):
        self.assertEqual(self.origins("https://weave.vercel.app"), ["https://weave.vercel.app"])

    def test_trailing_slash_is_ignored(self):
        # Browsers never send one, so the address would silently not match
        self.assertEqual(self.origins("https://weave.vercel.app/"), ["https://weave.vercel.app"])

    def test_comma_separated(self):
        self.assertEqual(self.origins("https://a.app, https://b.app"), ["https://a.app", "https://b.app"])

    def test_json_list(self):
        self.assertEqual(self.origins('["https://a.app"]'), ["https://a.app"])

    def test_wildcard(self):
        self.assertEqual(self.origins("*"), ["*"])


if __name__ == "__main__":
    unittest.main()
