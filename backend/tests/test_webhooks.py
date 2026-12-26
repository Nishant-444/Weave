"""Clerk tells Weave when an account is deleted. Only a message signed by Clerk may delete anything."""
import base64
import hashlib
import hmac
import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core import webhooks
from app.core.config import get_settings
from app.core.database import db
from app.main import app
from tests.helpers import OWNER, fake_transaction

SECRET = "whsec_" + base64.b64encode(b"a test key").decode()
COLLECTION = UUID(int=1)


def sign(body, message_id="msg_1", sent=None, secret=SECRET):
    sent = str(int(time.time() if sent is None else sent))
    key = base64.b64decode(secret.removeprefix("whsec_"))
    digest = hmac.new(key, f"{message_id}.{sent}.".encode() + body, hashlib.sha256).digest()
    return {"svix-id": message_id, "svix-timestamp": sent, "svix-signature": "v1," + base64.b64encode(digest).decode()}


def deleted(user_id=OWNER.owner_id):
    return json.dumps({"type": "user.deleted", "data": {"id": user_id, "deleted": True}}).encode()


class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.conn, transaction = fake_transaction(fetch=[{"id": COLLECTION}])
        self.delete_collection = AsyncMock()
        for target, name, value in [
            (db, "transaction", transaction),
            (webhooks, "delete_collection_data", self.delete_collection),
            (get_settings(), "clerk_webhook_secret", SecretStr(SECRET)),
        ]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(app, raise_server_exceptions=False)

    def send(self, body, headers=None):
        return self.client.post("/webhooks/clerk", content=body, headers=sign(body) if headers is None else headers)

    def assert_nothing_deleted(self):
        self.assertEqual(self.conn.mock_calls, [])
        self.delete_collection.assert_not_called()

    def test_signature_matches_the_example_from_svix(self):
        """Made by Svix, so this does not only compare our code with itself."""
        headers = {
            "svix-id": "msg_p5jXN8AQM9LWM0D4loKWxJek", "svix-timestamp": "1614265330",
            "svix-signature": "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=",
        }
        secret = SecretStr("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw")
        with patch.object(get_settings(), "clerk_webhook_secret", secret):
            self.assertEqual(
                webhooks.verify_webhook(headers, b'{"test": 2432232314}', now=1614265330), {"test": 2432232314})

    def test_deleted_account_loses_all_its_data(self):
        self.assertEqual(self.send(deleted()).status_code, 200)
        self.delete_collection.assert_awaited_once_with(self.conn, COLLECTION)
        statements = [(" ".join(c.args[0].split()), *c.args[1:]) for c in self.conn.execute.await_args_list]
        self.assertEqual(statements, [
            ("DELETE FROM guests WHERE claimed_by = $1;", OWNER.owner_id),
            ("DELETE FROM messages WHERE owner_id = $1;", OWNER.owner_id),
            ("DELETE FROM usage_counts WHERE key = ANY($1::text[]);",
             [f"{kind}:{OWNER.owner_id}" for kind in ("questions", "returned", "uploads")]),
        ])

    def test_repeating_it_is_harmless(self):
        self.conn.fetch.return_value = []
        self.assertEqual([self.send(deleted()).status_code for _ in range(2)], [200, 200])

    def test_one_valid_signature_of_several_is_enough(self):
        """Clerk sends two while its secret is being replaced."""
        headers = sign(deleted())
        headers["svix-signature"] = f"v1,bm90IGl0 v2,xyz {headers['svix-signature']}"
        self.assertEqual(self.send(deleted(), headers).status_code, 200)

    def test_untrusted_messages_delete_nothing(self):
        body, now = deleted(), time.time()
        good = sign(body)
        other_key = "whsec_" + base64.b64encode(b"another key").decode()
        for name, headers in {
            "wrong key": sign(body, secret=other_key),
            "changed body": sign(deleted("user_b")),
            "too old": sign(body, sent=now - 301),
            "from the future": sign(body, sent=now + 301),
            "timestamp is not a number": {**good, "svix-timestamp": "soon"},
            "no headers": {},
            "no signature": {k: v for k, v in good.items() if k != "svix-signature"},
            "other version": {**good, "svix-signature": good["svix-signature"].replace("v1,", "v2,")},
            "not ASCII": {**good, "svix-signature": "v1,é".encode()},
        }.items():
            with self.subTest(name):
                self.assertEqual(self.send(body, headers).status_code, 400)
                self.assert_nothing_deleted()

    def test_missing_or_unusable_secret_refuses_everything(self):
        for secret in (None, SecretStr(""), SecretStr("whsec_"), SecretStr("whsec_*")):
            with self.subTest(secret), patch.object(get_settings(), "clerk_webhook_secret", secret):
                body = deleted()
                self.assertEqual(self.send(body, sign(body, secret="whsec_")).status_code, 400)
                self.assert_nothing_deleted()

    def test_other_messages_do_nothing(self):
        for body in (b'{"type": "user.created", "data": {"id": "user_a"}}', b'{"type": "user.deleted", "data": {}}',
                     deleted("sample"), deleted("guest_1"), b"[]"):
            with self.subTest(body):
                self.assertEqual(self.send(body).status_code, 200)
                self.assert_nothing_deleted()

    def test_database_failure_makes_clerk_try_again(self):
        self.conn.execute.side_effect = RuntimeError("db down")
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertEqual(self.send(deleted()).status_code, 500)


if __name__ == "__main__":
    unittest.main()
