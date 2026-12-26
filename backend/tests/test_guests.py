"""A guest can try Weave on one file without an account, and keep it by signing up."""
import asyncio
import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api import collections, guest, ingest
from app.core import auth, guests, usage
from app.core.auth import Caller
from app.core.config import get_settings
from app.core.database import db
from app.main import app
from app.services import chat_history
from app.services.ingest_queue import IngestLimits, IngestQueue
from app.services.job_manager import JobManager
from tests.helpers import GUEST, OWNER, FakeCounts, fake_transaction, sign_in

COLLECTION = UUID("11111111-1111-1111-1111-111111111111")
DOCUMENT = UUID("22222222-2222-2222-2222-222222222222")
EXPIRES = datetime(2026, 12, 27, 9, 30, tzinfo=timezone.utc)
TOKEN = "a-guest-token"
TOKEN_HASH = hashlib.sha256(TOKEN.encode()).hexdigest()
MB = 1024 * 1024


class GuestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.conn, self.transaction = fake_transaction(fetch=[], fetchval=0)
        self.patch(db, "transaction", self.transaction)
        self.fetch_one = self.patch(db, "fetch_one", AsyncMock(return_value=None))
        self.fetch_val = self.patch(db, "fetch_val", AsyncMock(return_value=None))
        self.fetch_all = self.patch(db, "fetch_all", AsyncMock(return_value=[]))
        self.execute = self.patch(db, "execute", AsyncMock())
        for name, value in {
            "local_user_id": None, "questions_per_guest": 3, "guest_uploads_per_day": 20, "documents_per_user": 50,
        }.items():
            self.patch(get_settings(), name, value)
        guests.recent_creations.clear()
        self.addCleanup(guests.recent_creations.clear)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def statements(self):
        """What the transaction did, in order."""
        return [(" ".join(call.args[0].split()), *call.args[1:]) for call in self.conn.mock_calls]


class AccessTests(GuestCase):
    def ask(self, **headers):
        return self.client.get("/collections", headers={k.replace("_", "-"): v for k, v in headers.items()})

    def test_guest_token_is_stored_only_as_a_hash(self):
        self.fetch_one.return_value = {"questions_used": 0, "uploads_used": 0, "expires_at": EXPIRES}
        response = self.client.post("/guest")
        self.assertEqual(response.status_code, 201)
        token = response.json().pop("token")
        self.assertGreaterEqual(len(token), 43)
        self.assertEqual(response.json(), {
            "token": token, "questions_left": 3, "uploads_left": 1, "expires_at": "2026-12-27T09:30:00Z",
        })
        [call] = self.fetch_one.await_args_list
        self.assertIn("INSERT INTO guests", call.args[0])
        self.assertIn("INTERVAL '24 hours'", call.args[0])
        self.assertEqual(call.args[1:], (hashlib.sha256(token.encode()).hexdigest(),))

    def test_guest_is_identified_by_the_token(self):
        self.fetch_val.return_value = GUEST.guest_id
        self.assertEqual(self.ask(X_Guest_Token=TOKEN).status_code, 200)
        self.assertEqual(self.fetch_val.await_args.args[1:], (TOKEN_HASH,))
        self.assertEqual(self.fetch_all.await_args.args[1:], (GUEST.owner_id,))

    def test_unknown_guest_token_returns_401(self):
        response = self.ask(X_Guest_Token="made-up")
        self.assertEqual(response.status_code, 401)
        self.fetch_all.assert_not_called()

    def test_expired_guest_returns_401(self):
        """Expired guests are deleted, so an unknown token gets the same answer."""
        response = self.ask(X_Guest_Token=TOKEN)
        self.assertEqual((response.status_code, response.json()), (401, {
            "detail": "Your trial has expired and its file is no longer available.", "code": "guest_expired",
        }))
        sql = self.fetch_val.await_args.args[0]
        self.assertIn("expires_at > NOW()", sql)
        self.assertIn("claimed_by IS NULL", sql)

    def test_bad_user_token_never_becomes_a_guest(self):
        self.fetch_val.return_value = GUEST.guest_id
        for value in ("Bearer nonsense", "Basic abc", "Bearer"):
            with self.subTest(value):
                response = self.ask(Authorization=value, X_Guest_Token=TOKEN)
                self.assertEqual((response.status_code, response.json()["detail"]), (401, "Please sign in."))
        self.fetch_val.assert_not_called()

    def test_guests_cannot_see_each_other(self):
        """The database finds nothing for this owner, as for someone else's collection."""
        sign_in(self, GUEST)
        for path in (f"/collections/{COLLECTION}", f"/document/{DOCUMENT}/text"):
            self.assertEqual(self.client.get(path).status_code, 404)
            self.assertEqual(self.fetch_one.await_args.args[2], GUEST.owner_id)

    def test_what_is_left(self):
        sign_in(self, GUEST)
        self.fetch_one.return_value = {"questions_used": 2, "uploads_used": 1, "expires_at": EXPIRES}
        left = {"questions_left": 1, "uploads_left": 0, "expires_at": "2026-12-27T09:30:00Z"}
        self.assertEqual(self.client.get("/guest").json(), left)
        self.fetch_one.return_value["questions_used"] = 5  # after the setting was lowered
        self.assertEqual(self.client.get("/guest").json()["questions_left"], 0)
        with patch.object(get_settings(), "questions_per_guest", 0):
            self.assertIsNone(self.client.get("/guest").json()["questions_left"])

    def test_users_have_no_trial(self):
        sign_in(self, OWNER)
        self.assertEqual(self.client.get("/guest").status_code, 404)

    def test_creating_guests_is_limited(self):
        self.fetch_one.return_value = {"questions_used": 0, "uploads_used": 0, "expires_at": EXPIRES}
        with patch.object(guests.time, "monotonic", return_value=1000.0) as clock:
            self.assertEqual({self.client.post("/guest").status_code for _ in range(30)}, {201})
            response = self.client.post("/guest")
            self.assertEqual((response.status_code, response.json()["code"]), (429, "busy"))
            self.assertEqual(self.fetch_one.await_count, 30)
            clock.return_value = 1060.0
            self.assertEqual(self.client.post("/guest").status_code, 201)

    def test_guest_cannot_create_a_collection(self):
        sign_in(self, GUEST)
        response = self.client.post("/collections", json={"name": "Second"})
        self.assertEqual((response.status_code, response.json()["code"]), (403, "sign_up"))
        self.fetch_one.assert_not_called()


class UploadTests(GuestCase):
    def setUp(self):
        super().setUp()
        sign_in(self, GUEST)
        self.usage = FakeCounts(self)
        self.queue = IngestQueue()
        self.jobs = []
        self.patch(self.queue, "submit", self.jobs.append)
        self.patch(ingest, "ingest_queue", self.queue)
        self.patch(ingest, "job_manager", JobManager())
        self.process = self.patch(ingest, "process_csv_document", AsyncMock(return_value=True))
        self.own_chat = None  # the ID of the guest's chat, once there is one
        self.conn.fetchval.side_effect = self.fetchval
        self.conn.fetchrow.return_value = {"id": DOCUMENT}

    async def fetchval(self, sql, *args):
        if sql == ingest.RENAME_CHAT_SQL:
            return self.own_chat
        if sql == ingest.CREATE_CHAT_SQL:
            self.own_chat = COLLECTION
            return COLLECTION
        return await self.usage.fetch_val(sql, *args)

    def upload(self, name="Report 2024.csv", content=b"x\n1\n", **data):
        return self.client.post("/upload", files={"file": (name, content)}, data=data)

    def created(self):
        return [call.args[1:] for call in self.conn.fetchval.await_args_list if call.args[0] == ingest.CREATE_CHAT_SQL]

    def test_guest_upload_creates_a_chat_named_after_the_file(self):
        response = self.upload()
        self.assertEqual((response.status_code, response.json()["collection_id"]), (202, str(COLLECTION)))
        self.assertEqual(self.created(), [(GUEST.owner_id, "Report 2024")])
        self.assertEqual(self.conn.fetchrow.await_args.args[1], COLLECTION)

    def test_long_and_empty_names(self):
        self.assertEqual(ingest.chat_name("x" * 200 + ".csv"), "x" * 100)
        self.assertEqual(ingest.chat_name(" .csv"), "My file")

    async def test_guest_file_has_smaller_limits(self):
        self.upload()
        await self.jobs[0]()
        self.assertEqual(self.process.await_args.args[-1], IngestLimits(max_pages=50, max_rows=5000))

    def test_second_guest_upload_is_refused(self):
        """Nothing depends on the first file still being there, so deleting it changes nothing."""
        self.assertEqual(self.upload().status_code, 202)
        self.conn.reset_mock()
        response = self.upload()
        self.assertEqual((response.status_code, response.json()), (
            429, {"detail": "Sign up free to upload more files.", "code": "guest_upload"}))
        self.assertEqual(self.statements(), [])  # refused before the file was read
        self.assertEqual(len(self.jobs), 1)

    async def test_two_uploads_at_once(self):
        """Both pass the check before the file is read, so the claim itself must refuse the second."""
        self.patch(ingest, "check_guest_upload", AsyncMock())
        self.assertEqual([self.upload().status_code for _ in range(2)], [202, 429])
        self.assertEqual(len(self.jobs), 1)

    def test_upload_after_a_failed_one_uses_the_same_chat(self):
        self.upload("broken.csv")
        self.usage.guest["uploads_used"] = 0  # given back
        response = self.upload("Report.csv")
        self.assertEqual((response.status_code, response.json()["collection_id"]), (202, str(COLLECTION)))
        self.assertEqual(len(self.created()), 1)
        renamed = [c.args[1:] for c in self.conn.fetchval.await_args_list if c.args[0] == ingest.RENAME_CHAT_SQL]
        self.assertEqual(renamed[-1], (GUEST.owner_id, "Report"))

    def test_guest_file_over_5_mb_returns_413(self):
        self.assertEqual(self.upload(content=b"x" * (5 * MB)).status_code, 202)
        self.usage.guest["uploads_used"] = 0
        for size in (5 * MB + 1, 7 * MB):
            with self.subTest(size):
                response = self.upload(content=b"x" * size)
                self.assertEqual(response.status_code, 413)
                self.assertIn("5 MB", response.json()["detail"])
        self.assertEqual(self.usage.guest["uploads_used"], 0)
        self.assertEqual(len(self.jobs), 1)

    async def test_large_guest_file_is_not_read(self):
        receive = AsyncMock(side_effect=AssertionError("the file was read"))
        sent = []

        async def send(message):
            sent.append(message)

        await app({
            "type": "http", "method": "POST", "path": "/upload", "raw_path": b"/upload", "query_string": b"",
            "headers": [(b"content-type", b"multipart/form-data; boundary=x"), (b"content-length", b"%d" % (7 * MB))],
            "http_version": "1.1", "scheme": "http", "server": ("test", 80), "client": ("test", 1), "root_path": "",
        }, receive, send)
        self.assertEqual(sent[0]["status"], 413)

    def test_daily_guest_upload_limit(self):
        self.usage.counts["guest_uploads"] = 19
        self.assertEqual(self.upload().status_code, 202)
        self.assertEqual(self.usage.counts["guest_uploads"], 20)
        self.usage.guest["uploads_used"] = 0  # another guest
        response = self.upload()
        self.assertEqual((response.status_code, response.json()["code"]), (429, "guest_upload"))
        self.assertIn("midnight Pacific time", response.json()["detail"])
        self.usage.guest["uploads_used"] = 0  # which the database does by undoing the transaction
        with patch.object(get_settings(), "guest_uploads_per_day", 0):
            self.assertEqual(self.upload().status_code, 202)

    def test_users_must_choose_a_chat(self):
        sign_in(self, OWNER)
        self.assertEqual(self.upload().status_code, 422)
        self.assertEqual(self.statements(), [])

    def test_guest_can_delete_their_file(self):
        self.fetch_one.return_value = {"id": DOCUMENT, "collection_id": COLLECTION, "is_sample": False}
        self.assertEqual(self.client.delete(f"/document/{DOCUMENT}").status_code, 204)
        self.assertFalse([s for s in self.statements() if "guests" in s[0]])


class ClaimTests(GuestCase):
    def setUp(self):
        super().setUp()
        self.job_manager = self.patch(guests, "job_manager", JobManager())
        self.job_id = self.job_manager.create_job(str(DOCUMENT), GUEST.owner_id)
        sign_in(self, OWNER)
        self.conn.fetchrow.return_value = {"id": GUEST.guest_id, "claimed_by": None, "is_expired": False}
        self.taken = []
        self.conn.fetch.side_effect = self.fetch

    async def fetch(self, sql, owner_id):
        if owner_id == GUEST.owner_id:
            return [{"id": COLLECTION, "name": "Report"}]
        return [{"id": UUID(int=n), "name": name} for n, name in enumerate(self.taken)]

    def claim(self, token=TOKEN):
        return self.client.post("/guest/claim", headers={"X-Guest-Token": token} if token else {})

    def moved(self):
        return [s for s in self.statements() if s[0].startswith("UPDATE")]

    def test_claim_moves_collections_messages_and_jobs(self):
        response = self.claim()
        self.assertEqual((response.status_code, response.json()), (200, {"collection_id": str(COLLECTION)}))
        # Everything is on one connection, so in one transaction
        lock = self.statements()[0]
        self.assertIn("FROM guests WHERE token_hash = $1 FOR UPDATE", lock[0])
        self.assertEqual(lock[1:], (TOKEN_HASH,))
        self.assertEqual(self.moved(), [
            ("UPDATE collections SET owner_id = $1, name = $2 WHERE id = $3;", OWNER.owner_id, "Report", COLLECTION),
            ("UPDATE messages SET owner_id = $1 WHERE owner_id = $2;", OWNER.owner_id, GUEST.owner_id),
            ("UPDATE guests SET claimed_by = $1, claimed_collection = $2 WHERE id = $3;",
             OWNER.owner_id, COLLECTION, GUEST.guest_id),
        ])
        self.assertTrue(self.job_manager.is_owner(self.job_id, OWNER.owner_id))
        self.assertFalse(self.job_manager.is_owner(self.job_id, GUEST.owner_id))

    def test_failed_claim_moves_no_jobs(self):
        self.conn.execute.side_effect = RuntimeError("db down")
        self.assertEqual(self.claim().status_code, 500)
        self.assertTrue(self.job_manager.is_owner(self.job_id, GUEST.owner_id))

    def test_claim_twice_by_the_same_user_is_harmless(self):
        """It gives the same answer, because the first one may have been lost on its way to the page."""
        for moved in (COLLECTION, None):
            with self.subTest(moved):
                self.conn.fetchrow.return_value = {
                    "id": GUEST.guest_id, "claimed_by": OWNER.owner_id, "is_expired": True, "claimed_collection": moved}
                response = self.claim()
                self.assertEqual(
                    (response.status_code, response.json()), (200, {"collection_id": moved and str(moved)}))
                self.assertEqual(self.moved(), [])

    def test_refused_claims_return_404(self):
        for name, row in {
            "test_claim_by_another_user_returns_404": {"claimed_by": "user_b", "is_expired": False},
            "test_claim_of_an_expired_guest_returns_404": {"claimed_by": None, "is_expired": True},
            "unknown token": None,
        }.items():
            with self.subTest(name):
                self.conn.fetchrow.return_value = row and {"id": GUEST.guest_id, **row}
                self.assertEqual(self.claim().status_code, 404)
        self.assertEqual(self.claim(token=None).status_code, 404)
        self.assertEqual(self.moved(), [])

    def test_name_clash_adds_a_number(self):
        self.taken = ["report", "Other"]
        self.claim()
        self.assertEqual(self.moved()[0][2], "Report (2)")
        self.taken.append("REPORT (2)")
        self.conn.reset_mock()
        self.claim()
        self.assertEqual(self.moved()[0][2], "Report (3)")

    def test_numbered_name_is_not_too_long(self):
        self.assertEqual(guests.free_name("x" * 100, {"x" * 100}), "x" * 96 + " (2)")

    def test_a_guest_cannot_claim(self):
        sign_in(self, GUEST)
        response = self.claim()
        self.assertEqual((response.status_code, response.json()["detail"]), (401, "Please sign in."))
        self.assertEqual(self.statements(), [])

    async def test_answer_finished_after_claiming_is_saved_for_the_user(self):
        """The guest's row is locked, so that a claim at the same moment comes before or after the whole save."""
        sql = " ".join(chat_history.SAVE_SQL.split())
        self.assertIn("SELECT claimed_by FROM guests", sql)
        self.assertIn("FOR SHARE", sql)
        self.assertEqual(sql.count("COALESCE((SELECT claimed_by FROM guest), $2)"), 2)


class CleanUpTests(GuestCase):
    def setUp(self):
        super().setUp()
        self.fetch_all.return_value = [{"id": GUEST.guest_id}]
        self.conn.fetchval.return_value = GUEST.guest_id
        self.owned = {GUEST.owner_id: [{"id": COLLECTION}]}
        self.conn.fetch.side_effect = self.fetch

    async def fetch(self, sql, key):
        return self.owned.get(key, []) if "FROM collections" in sql else [{"table_name": "csv_doc_a"}]

    async def test_expired_guest_data_is_deleted(self):
        self.assertEqual(await guests.delete_expired_guests(), 1)
        self.assertIn("expires_at < NOW() - INTERVAL", self.fetch_all.await_args.args[0])
        steps = [s[0] for s in self.statements()]
        expected = [
            "FROM guests WHERE id = $1 FOR UPDATE", "FROM collections WHERE owner_id = $1",
            "FROM collections WHERE id = $1 FOR UPDATE", "FROM csv_tables", 'DROP TABLE IF EXISTS "csv_doc_a"',
            "DROP ROLE", "DELETE FROM collections", "DELETE FROM messages WHERE owner_id = $1", "DELETE FROM guests",
        ]
        self.assertEqual(len(steps), len(expected), steps)
        for step, text in zip(steps, expected):
            self.assertIn(text, step)

    async def test_claimed_data_is_never_deleted(self):
        """After claiming, nothing belongs to the guest's own ID any more. Only the guest is removed."""
        self.owned = {OWNER.owner_id: [{"id": COLLECTION}]}
        await guests.delete_expired_guests()
        self.assertFalse([s for s in self.statements() if "DROP" in s[0] or "DELETE FROM collections" in s[0]])
        for sql, *args in self.statements():
            self.assertIn(args[0], (GUEST.guest_id, GUEST.owner_id), sql)

    async def test_guest_deleted_by_another_server_is_skipped(self):
        self.conn.fetchval.return_value = None
        self.assertEqual(await guests.delete_expired_guests(), 0)
        self.assertEqual(len(self.statements()), 1)

    async def test_one_failure_does_not_stop_the_rest(self):
        other = UUID(int=7)
        self.fetch_all.return_value = [{"id": other}, {"id": GUEST.guest_id}]

        async def fetchval(sql, guest_id):
            if guest_id == other:
                raise RuntimeError("locked")
            return guest_id

        self.conn.fetchval.side_effect = fetchval
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertEqual(await guests.delete_expired_guests(), 1)

    async def test_clean_up_repeats_after_a_failure(self):
        self.fetch_all.side_effect = [RuntimeError("db down"), []]
        with patch.object(guests.asyncio, "sleep", AsyncMock(side_effect=[None, asyncio.CancelledError])) as sleep:
            with self.assertLogs("uvicorn.error", level="ERROR"), self.assertRaises(asyncio.CancelledError):
                await guests.clean_up_hourly()
        sleep.assert_awaited_with(3600)
        self.assertEqual(self.fetch_all.await_count, 2)
        [call] = self.execute.await_args_list
        self.assertIn("DELETE FROM usage_counts WHERE day <", call.args[0])


if __name__ == "__main__":
    unittest.main()
