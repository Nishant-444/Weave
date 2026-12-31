"""Only a valid Clerk token, or local mode, says who is asking."""
import time
import unittest
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from app.core import auth
from app.core.config import Settings

ISSUER = "https://weave.clerk.accounts.dev"
SITE = "http://localhost:5173"


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def public_pem(key):
    return key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


KEY, OTHER_KEY = new_key(), new_key()
CLERK = {"clerk_jwt_key": public_pem(KEY), "clerk_issuer": ISSUER, "clerk_authorized_parties": [SITE]}
NOTHING = {"clerk_jwt_key": None, "clerk_issuer": None, "clerk_authorized_parties": [], "local_user_id": None}


def settings(**values):
    """Settings that ignore the local .env."""
    defaults = {"app_env": "development", "database_url": "postgresql://x", "sql_database_url": "postgresql://s:p@x",
                "gemini_api_key": "x"}
    return Settings(_env_file=None, **{**defaults, **NOTHING, **values})


def token(key=KEY, algorithm="RS256", **changes):
    """A valid token with some claims changed, or removed with None."""
    now = int(time.time())
    claims = {"sub": "user_a", "iss": ISSUER, "azp": SITE, "iat": now, "nbf": now - 10, "exp": now + 60, **changes}
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, key, algorithm=algorithm)


def hs256_with_public_key():
    """PyJWT refuses to sign this, so an attacker's token is built by hand."""
    import hashlib
    import hmac
    from jwt.utils import base64url_encode

    unsigned = token(key="x" * 32, algorithm="HS256").rsplit(".", 1)[0]
    signature = hmac.new(public_pem(KEY).encode(), unsigned.encode(), hashlib.sha256).digest()
    return f"{unsigned}.{base64url_encode(signature).decode()}"


class CallerTests(unittest.IsolatedAsyncioTestCase):
    def use(self, **values):
        patcher = patch.object(auth, "get_settings", return_value=settings(**values))
        patcher.start()
        self.addCleanup(patcher.stop)

    async def caller(self, header):
        headers = [] if header is None else [(b"authorization", header.encode())]
        return await auth.current_caller(Request({"type": "http", "headers": headers}))

    async def assert_refused(self, header):
        with self.assertRaises(HTTPException) as raised:
            await self.caller(header)
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(raised.exception.detail, "Please sign in.")

    async def test_valid_token_returns_the_user_id(self):
        self.use(**CLERK)
        self.assertEqual(await self.caller(f"Bearer {token()}"), auth.Caller("user_a"))

    async def test_user_is_not_a_guest(self):
        self.use(**CLERK)
        self.assertIs((await self.caller(f"Bearer {token()}")).is_guest, False)

    async def test_missing_azp_is_accepted(self):
        self.use(**CLERK)
        self.assertEqual(await self.caller(f"Bearer {token(azp=None)}"), auth.Caller("user_a"))

    async def test_bad_tokens_return_401(self):
        self.use(**CLERK)
        now = int(time.time())
        bad = {
            "expired": token(exp=now - 30),
            "not valid yet": token(nbf=now + 60),
            "other key": token(key=OTHER_KEY),
            "wrong issuer": token(iss="https://evil.example"),
            "wrong site": token(azp="https://evil.example"),
            "no sub": token(sub=None),
            "empty sub": token(sub=""),
            "no exp": token(exp=None),
            "no nbf": token(nbf=None),
            "no issuer": token(iss=None),
            "algorithm none": token(key=None, algorithm="none"),
            "HS256 signed with the public key": hs256_with_public_key(),
        }
        for name, value in bad.items():
            with self.subTest(name), self.assertLogs("uvicorn.error", level="WARNING") as logs:
                await self.assert_refused(f"Bearer {value}")
                self.assertNotIn(value, "\n".join(logs.output))

    async def test_small_clock_difference_is_accepted(self):
        self.use(**CLERK)
        now = int(time.time())
        self.assertEqual(await self.caller(f"Bearer {token(exp=now - 2)}"), auth.Caller("user_a"))
        self.assertEqual(await self.caller(f"Bearer {token(nbf=now + 3)}"), auth.Caller("user_a"))

    async def test_malformed_headers_return_401(self):
        self.use(**CLERK)
        for header in (None, "", "Bearer", "Bearer ", "Basic abc", f"Basic {token()}", "Bearer not-a-token"):
            with self.subTest(header):
                await self.assert_refused(header)

    async def test_without_clerk_settings_every_token_is_refused(self):
        self.use()
        await self.assert_refused(f"Bearer {token()}")

    async def test_unreadable_key_refuses_instead_of_crashing(self):
        self.use(**{**CLERK, "clerk_jwt_key": "not a key"})
        await self.assert_refused(f"Bearer {token()}")

    async def test_key_with_escaped_newlines_works(self):
        self.use(**{**CLERK, "clerk_jwt_key": public_pem(KEY).replace("\n", "\\n")})
        self.assertEqual(await self.caller(f"Bearer {token()}"), auth.Caller("user_a"))

    async def test_local_user_needs_no_token(self):
        self.use(local_user_id="user_local")
        self.assertEqual(await self.caller(None), auth.Caller("user_local"))


class SettingsTests(unittest.TestCase):
    def test_local_user_is_refused_outside_development(self):
        for app_env in ("production", "staging"):
            with self.subTest(app_env), self.assertRaises(ValidationError):
                settings(app_env=app_env, local_user_id="user_local")

    def test_authorized_parties_use_the_same_formats_as_cors_origins(self):
        for value in ("https://a.app/, https://b.app", '["https://a.app", "https://b.app"]'):
            with self.subTest(value):
                parties = settings(clerk_authorized_parties=value).clerk_authorized_parties
                self.assertEqual(parties, ["https://a.app", "https://b.app"])

    def test_startup_warns_when_nobody_can_sign_in(self):
        with patch.object(auth, "get_settings", return_value=settings()):
            with self.assertLogs("uvicorn.error", level="WARNING"):
                auth.warn_about_sign_in()
        for values in (CLERK, {"local_user_id": "user_local"}):
            with patch.object(auth, "get_settings", return_value=settings(**values)):
                with self.assertNoLogs("uvicorn.error", level="WARNING"):
                    auth.warn_about_sign_in()


    def test_startup_warns_when_local_mode_replaces_clerk(self):
        """Everyone who signs in would share one owner's data."""
        with patch.object(auth, "get_settings", return_value=settings(**CLERK, local_user_id="user_local")):
            with self.assertLogs("uvicorn.error", level="WARNING") as logs:
                auth.warn_about_sign_in()
        self.assertIn("LOCAL_USER_ID", logs.output[0])


if __name__ == "__main__":
    unittest.main()
