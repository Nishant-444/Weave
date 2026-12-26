"""Everyone can read the sample and ask about it. Nobody can change it."""
import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi.testclient import TestClient

from app.core import usage
from app.core.config import get_settings
from app.core.database import db
from app.db import load_sample
from app.main import app
from tests.helpers import GUEST, OWNER, FakeCounts, fake_transaction, sign_in

SAMPLE = UUID("44444444-4444-4444-4444-444444444444")
DOCUMENT = UUID("22222222-2222-2222-2222-222222222222")
MESSAGES = f"/collections/{SAMPLE}/messages"


class SampleCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.conn, transaction = fake_transaction(fetch=[], fetchval=0)
        self.row = {
            "id": SAMPLE, "collection_id": SAMPLE, "name": "Sample: Northwind Cycles", "description": None,
            "created_at": datetime.now(timezone.utc), "filename": "f.pdf", "type": "pdf", "total_pages": 1,
            "is_sample": True, "document_count": 2,
        }
        for name, mock in {
            "transaction": transaction, "fetch_one": AsyncMock(return_value=self.row),
            "fetch_all": AsyncMock(return_value=[]), "fetch_val": AsyncMock(return_value=2),
            "execute": AsyncMock(), "disconnect": AsyncMock(),
        }.items():
            self.patch(db, name, mock)
        self.patch(get_settings(), "local_user_id", None)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def as_each_caller(self):
        for caller in (OWNER, GUEST):
            sign_in(self, caller)
            with self.subTest(caller.owner_id):
                yield caller


class AccessTests(SampleCase):
    def test_everyone_can_read_the_sample(self):
        for _ in self.as_each_caller():
            for path in (f"/collections/{SAMPLE}", f"/documents?collection_id={SAMPLE}", MESSAGES,
                         f"/insights?collection_id={SAMPLE}", f"/document/{DOCUMENT}/text"):
                self.assertEqual(self.client.get(path).status_code, 200, path)
            self.assertIs(self.client.get(f"/collections/{SAMPLE}").json()["is_sample"], True)
        for call in db.fetch_one.await_args_list:
            self.assertIn("owner_id = $2 OR c.owner_id = 'sample'", call.args[0])

    def test_sample_is_listed_last_and_marked(self):
        db.fetch_all.return_value = [self.row]
        for caller in self.as_each_caller():
            self.assertIs(self.client.get("/collections").json()[0]["is_sample"], True)
            sql, *args = db.fetch_all.await_args.args
            self.assertIn("c.owner_id = $1 OR c.owner_id = 'sample'", sql)
            self.assertIn("ORDER BY is_sample, c.created_at", sql)
            self.assertEqual(args, [caller.owner_id])

    def test_nobody_can_change_the_sample(self):
        FakeCounts(self)
        upload = {"data": {"collection_id": str(SAMPLE)}, "files": {"file": ("f.csv", b"x\n1\n")}}
        for _ in self.as_each_caller():
            for method, path, body in [
                ("POST", "/upload", upload), ("DELETE", f"/collections/{SAMPLE}", {}),
                ("DELETE", f"/document/{DOCUMENT}", {}),
            ]:
                response = self.client.request(method, path, **body)
                self.assertEqual((response.status_code, response.json()["detail"]), (403, "The sample cannot be changed."))
        self.assertEqual(self.conn.mock_calls, [])
        db.execute.assert_not_called()

    def test_sample_chats_are_separate(self):
        for caller in self.as_each_caller():
            self.client.get(MESSAGES)
            self.assertEqual(db.fetch_all.await_args.args[1:], (SAMPLE, caller.owner_id))

    def test_own_sample_messages_can_be_cleared(self):
        for caller in self.as_each_caller():
            self.assertEqual(self.client.delete(MESSAGES).status_code, 204)
            self.assertEqual(db.execute.await_args.args[1:], (SAMPLE, caller.owner_id))


class LoadTests(SampleCase):
    def setUp(self):
        super().setUp()
        self.conn.fetchrow.return_value = {"id": DOCUMENT}
        self.old = None

        async def fetch_val(sql, *_):
            return SAMPLE if "INSERT INTO collections" in sql else self.old

        db.fetch_val.side_effect = fetch_val
        self.process_pdf = self.patch(load_sample, "process_pdf_document", AsyncMock(return_value=True))
        self.process_csv = self.patch(load_sample, "process_csv_document", AsyncMock(return_value=True))
        self.delete = self.patch(load_sample, "delete_collection_data", AsyncMock())

    async def load(self, replace=False):
        with redirect_stdout(io.StringIO()) as output:
            await load_sample.main(replace)
        return output.getvalue()

    async def test_sample_is_shown_only_when_both_files_are_ready(self):
        await self.load()
        [insert] = [c.args for c in db.fetch_val.await_args_list if "INSERT" in c.args[0]]
        self.assertNotIn("owner_id", insert[0])  # nobody sees a collection without an owner
        self.assertEqual(insert[1], "Sample: Northwind Cycles")
        self.assertEqual(self.process_pdf.await_args.args[2], "northwind_report.pdf")
        self.assertEqual(self.process_csv.await_args.args[2], "northwind_sales.csv")
        self.conn.execute.assert_awaited_with("UPDATE collections SET owner_id = 'sample' WHERE id = $1;", SAMPLE)
        self.delete.assert_not_called()

    async def test_existing_sample_is_kept(self):
        self.old = UUID(int=9)
        self.assertIn("--replace", await self.load())
        self.process_pdf.assert_not_called()
        self.assertEqual(self.conn.mock_calls, [])

    async def test_replacing_keeps_the_messages(self):
        self.old = UUID(int=9)
        await self.load(replace=True)
        moved = self.conn.execute.await_args_list[-2].args
        self.assertEqual(moved, ("UPDATE messages SET collection_id = $1 WHERE collection_id = $2;", SAMPLE, self.old))
        self.delete.assert_awaited_once_with(self.conn, self.old)

    async def test_failed_file_leaves_the_old_sample(self):
        self.old = UUID(int=9)
        self.process_csv.return_value = False
        with self.assertRaises(SystemExit):
            await self.load(replace=True)
        self.delete.assert_awaited_once_with(self.conn, SAMPLE)  # the unfinished new one
        self.assertFalse([c for c in self.conn.execute.await_args_list if "UPDATE" in c.args[0]])


if __name__ == "__main__":
    unittest.main()
