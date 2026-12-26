"""Uploads are processed one at a time, and never stay unfinished without an explanation."""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import fitz
from fastapi.testclient import TestClient

from app.api import ingest
from app.core import usage
from app.core.config import get_settings
from app.core.usage import LimitReached
from app.main import app
from app.services import csv_ingest_pipeline, ingest_pipeline, ingest_queue, insights
from app.services.ingest_queue import IngestLimits, IngestQueue
from app.services.job_manager import JobManager
from app.services.pdf_parser import ExtractedChunk
from tests.helpers import OWNER, fake_transaction, sign_in

COLLECTION = "11111111-1111-1111-1111-111111111111"
DOCUMENT = "22222222-2222-2222-2222-222222222222"
UPLOAD = {"data": {"collection_id": COLLECTION}, "files": {"file": ("f.csv", b"x\n1\n")}}
GUEST_LIMITS = IngestLimits(max_pages=50, max_rows=5000)


async def wait_until(condition):
    async with asyncio.timeout(1):
        while not condition():
            await asyncio.sleep(0)


class QueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.queue = IngestQueue()
        self.started, self.finished = [], []
        self.release = asyncio.Event()

    def job(self, name, error=None):
        async def run():
            self.started.append(name)
            await self.release.wait()
            if error:
                raise error
            self.finished.append(name)
        return run

    async def test_one_file_at_a_time(self):
        for name in "abc":
            self.queue.submit(self.job(name))
        await wait_until(lambda: self.started)
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual(self.started, ["a"])
        self.release.set()
        await wait_until(lambda: len(self.finished) == 3)
        self.assertEqual(self.finished, ["a", "b", "c"])
        # The queue starts again after it was empty
        self.queue.submit(self.job("d"))
        await wait_until(lambda: "d" in self.finished)

    async def test_a_failed_job_does_not_stop_the_queue(self):
        self.release.set()
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.queue.submit(self.job("a", RuntimeError("broken")))
            self.queue.submit(self.job("b"))
            await wait_until(lambda: self.finished == ["b"])

    async def test_five_files_can_wait(self):
        self.queue.submit(self.job("running"))
        await wait_until(lambda: self.started)
        for name in "abcde":
            self.queue.submit(self.job(name))
        with self.assertRaises(LimitReached) as raised:
            self.queue.submit(self.job("f"))
        self.assertEqual(raised.exception.code, "busy")
        self.assertEqual(raised.exception.message, "Weave is busy. Please try again in a few minutes.")

    async def test_a_reserved_place_is_kept_for_its_file(self):
        self.queue.submit(self.job("running"))
        await wait_until(lambda: self.started)
        for name in "abcd":
            self.queue.submit(self.job(name))
        with self.queue.reserve():
            with self.assertRaises(LimitReached), self.queue.reserve():
                pass
            self.queue.submit(self.job("e"))
        with self.assertRaises(LimitReached), self.queue.reserve():
            pass

    async def test_a_place_is_free_again_when_the_upload_failed(self):
        for _ in range(10):
            with self.assertRaises(ValueError), self.queue.reserve():
                raise ValueError("the file is empty")
        with self.queue.reserve():
            pass


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        sign_in(self)
        self.conn, transaction = fake_transaction(fetchval=0, fetchrow={"id": UUID(DOCUMENT)})
        self.queue = IngestQueue()
        for target, name, value in [
            (ingest, "get_collection", AsyncMock(return_value={"id": UUID(COLLECTION)})),
            (ingest, "ingest_queue", self.queue),
            (ingest.db, "transaction", transaction),
            (get_settings(), "documents_per_user", 50),
            (get_settings(), "uploads_per_user_day", 50),
        ]:
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def statements(self):
        return [call.args[0] for call in self.conn.mock_calls]

    def test_sixth_waiting_file_is_refused(self):
        self.queue.waiting.extend([None] * 5)
        response = self.client.post("/upload", **UPLOAD)
        self.assertEqual((response.status_code, response.json()["code"]), (429, "busy"))
        self.assertEqual(self.conn.mock_calls, [])  # no document is left behind

    def test_document_limit_is_checked_and_inserted_together(self):
        with patch.object(self.queue, "submit") as submit:
            self.conn.fetchval.return_value = 49
            self.assertEqual(self.client.post("/upload", **UPLOAD).status_code, 202)
            # One connection, so one transaction. The lock makes two uploads of one person wait for each other.
            lock, count, claim, insert = self.statements()
            self.assertIn("pg_advisory_xact_lock", lock)
            self.assertIn("COUNT(*)", count)
            self.assertEqual(claim, usage.CLAIM_SQL)
            self.assertIn("INSERT INTO documents", insert)
            self.assertEqual(self.conn.execute.await_args.args[1:], (OWNER.owner_id,))
            self.assertEqual(self.conn.fetchval.await_args_list[0].args[1:], (OWNER.owner_id,))
            submit.assert_called_once()

            self.conn.fetchval.return_value = 50
            response = self.client.post("/upload", **UPLOAD)
            self.assertEqual((response.status_code, response.json()), (429, {
                "detail": "You have reached the limit of 50 documents. Delete one to add another.", "code": "documents",
            }))
            self.assertEqual(self.conn.fetchrow.await_count, 1)
            submit.assert_called_once()

    def test_daily_upload_limit(self):
        """Deleting a file makes room for another, but each PDF uses an AI request."""
        async def fetchval(sql, *args):
            if sql == usage.CLAIM_SQL:
                self.assertEqual(args, (f"uploads:{OWNER.owner_id}", 50))
                return None
            return 0

        self.conn.fetchval.side_effect = fetchval
        with patch.object(self.queue, "submit"):
            response = self.client.post("/upload", **UPLOAD)
            self.assertEqual((response.status_code, response.json()), (429, {
                "detail": "You have used today's 50 uploads. More are available after midnight Pacific time.",
                "code": "user_uploads",
            }))
            self.conn.fetchrow.assert_not_called()
            with patch.object(get_settings(), "uploads_per_user_day", 0):
                self.assertEqual(self.client.post("/upload", **UPLOAD).status_code, 202)

    def test_zero_turns_the_document_limit_off(self):
        self.conn.fetchval.return_value = 10_000
        with patch.object(get_settings(), "documents_per_user", 0), patch.object(self.queue, "submit"):
            self.assertEqual(self.client.post("/upload", **UPLOAD).status_code, 202)


class PipelineCase(unittest.IsolatedAsyncioTestCase):
    """The real pipelines, with the database, the AI and the embedding model replaced."""

    def setUp(self):
        self.jobs = JobManager()
        self.job_id = self.jobs.create_job(DOCUMENT, OWNER.owner_id)
        self.execute = AsyncMock()
        self.embed = Mock(side_effect=lambda texts: [[0.0]] * len(texts))
        self.conn, transaction = fake_transaction()
        self.db = Mock(execute=self.execute, execute_many=AsyncMock(), transaction=transaction,
                       fetch_val=AsyncMock(return_value=UUID(DOCUMENT)))
        self.insights = AsyncMock()
        for module in (ingest_pipeline, csv_ingest_pipeline):
            self.patch(module, "job_manager", self.jobs)
            self.patch(module, "db", self.db)
            self.patch(module.embedding_service, "embed_texts", self.embed)
        self.patch(ingest_queue, "job_manager", self.jobs)
        self.patch(ingest_queue, "db", self.db)
        self.patch(ingest_pipeline, "save_pdf_insights", self.insights)
        self.patch(csv_ingest_pipeline, "save_csv_insights", self.insights)

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def process(self, kind, content, limits=IngestLimits()):
        run = ingest_pipeline.process_pdf_document if kind == "pdf" else csv_ingest_pipeline.process_csv_document
        return await run(DOCUMENT, COLLECTION, f"f.{kind}", content, self.job_id, limits)

    def assert_failed_with(self, message):
        """Both places where people see the error."""
        self.assertEqual(self.jobs.jobs[self.job_id].stage, "failed")
        self.assertEqual(self.jobs.jobs[self.job_id].error, message)
        [saved] = [c.args for c in self.conn.execute.await_args_list if "status = 'failed'" in c.args[0]]
        self.assertEqual(saved[1:], (message, UUID(DOCUMENT)))


def pdf(pages):
    document = fitz.open()
    for _ in range(pages):
        document.new_page().insert_text((72, 72), "Northwind sold 5 bicycles in the first quarter of the year 2024.")
    return document.tobytes()


class PipelineTests(PipelineCase):
    async def test_unexpected_errors_are_hidden(self):
        for kind in ("pdf", "csv"):
            with self.subTest(kind):
                self.conn.execute.reset_mock()
                self.embed.side_effect = RuntimeError("db.internal refused")
                content = pdf(1) if kind == "pdf" else b"x\n1\n"
                with self.assertLogs("uvicorn.error", level="ERROR") as logs:
                    self.assertIs(await self.process(kind, content), False)
                self.assert_failed_with("This file could not be processed.")
                self.assertNotIn("db.internal", self.jobs.jobs[self.job_id].model_dump_json())
                self.assertIn("db.internal refused", "\n".join(logs.output))

    async def test_unreadable_file_is_explained(self):
        for kind, content, message in [
            ("csv", b"x\n", "CSV contains headers but no data rows."),
            ("pdf", b"not a pdf", "This file could not be processed."),
        ]:
            with self.subTest(kind), self.assertLogs("uvicorn.error", level="ERROR"):
                self.conn.execute.reset_mock()
                await self.process(kind, content)
                self.assert_failed_with(message)

    async def test_too_many_pages(self):
        self.assertIs(await self.process("pdf", pdf(50), GUEST_LIMITS), True)
        self.embed.reset_mock()
        self.insights.reset_mock()
        self.conn.execute.reset_mock()
        with (
            self.assertLogs("uvicorn.error", level="ERROR"),
            patch("app.services.pdf_parser.pytesseract.image_to_string") as ocr,
        ):
            await self.process("pdf", pdf(51), GUEST_LIMITS)
        self.assert_failed_with("Without an account, a PDF can have up to 50 pages.")
        for work in (self.embed, self.insights, ocr):
            work.assert_not_called()

    async def test_too_many_rows(self):
        self.assertIs(await self.process("csv", b"x\n" + b"1\n" * 5000, GUEST_LIMITS), True)
        self.embed.reset_mock()
        self.insights.reset_mock()
        self.db.execute_many.reset_mock()
        with self.assertLogs("uvicorn.error", level="ERROR"):
            await self.process("csv", b"x\n" + b"1\n" * 5001, GUEST_LIMITS)
        self.assert_failed_with("Without an account, a CSV can have up to 5,000 rows.")
        for work in (self.embed, self.insights, self.db.execute_many):
            work.assert_not_called()

    async def test_failed_file_leaves_nothing_to_search(self):
        """Search and SQL do not check the status, so a second upload would count everything twice."""
        self.insights.side_effect = RuntimeError("late failure")  # after the chunks and the table are saved
        for kind, content in [("pdf", pdf(1)), ("csv", b"x\n1\n")]:
            with self.subTest(kind), self.assertLogs("uvicorn.error", level="ERROR"):
                self.conn.execute.reset_mock()
                self.assertIs(await self.process(kind, content), False)
                statements = [c.args[0] for c in self.conn.execute.await_args_list]
                for table in ("chunks", "document_pages", "insights", "csv_tables"):
                    self.assertIn(f"DELETE FROM {table} WHERE document_id = $1;", statements)
                self.assertIn(f'DROP TABLE IF EXISTS "csv_doc_{UUID(DOCUMENT).hex}";', statements)

    async def test_users_have_no_page_or_row_limit(self):
        self.assertIs(await self.process("pdf", pdf(51)), True)
        self.assertIs(await self.process("csv", b"x\n" + b"1\n" * 5001), True)

    async def test_ai_that_never_answers_does_not_block_the_queue(self):
        async def never_answers(*_):
            await asyncio.sleep(5)

        self.patch(insights, "AI_TIMEOUT_SECONDS", 0.01)
        self.patch(insights, "generate_llm_text", never_answers)
        self.patch(insights, "check_daily_ai_requests", AsyncMock())
        with self.assertLogs("uvicorn.error", level="ERROR") as logs:
            async with asyncio.timeout(1):
                self.assertEqual(await insights.save_pdf_insights(DOCUMENT, COLLECTION, [ExtractedChunk(1, 0, "5")]), 0)
        self.assertIn("TimeoutError", logs.output[0])


class GiveBackTests(PipelineCase):
    async def test_failed_guest_upload_is_given_back(self):
        """Before the page is told, because it then asks how many uploads are left."""
        stage_then = []

        async def execute(sql, *args):
            if sql == usage.RETURN_GUEST_UPLOAD_SQL:
                self.assertEqual(args, (UUID(DOCUMENT),))
                stage_then.append(self.jobs.jobs[self.job_id].stage)

        self.conn.execute.side_effect = execute
        with self.assertLogs("uvicorn.error", level="ERROR"):
            await self.process("csv", b"x\n")
        self.assertEqual(stage_then, ["parsing"])
        # A finished one is not
        await self.process("csv", b"x\n1\n")
        self.assertEqual(len(stage_then), 1)


class OverlappingServersTests(PipelineCase):
    async def test_file_that_another_server_marked_as_failed_is_not_completed(self):
        self.db.fetch_val.return_value = None  # its status is not "processing" any more
        for kind, content in [("pdf", pdf(1)), ("csv", b"x\n1\n")]:
            with self.subTest(kind), self.assertLogs("uvicorn.error", level="ERROR"):
                self.conn.execute.reset_mock()
                self.assertIs(await self.process(kind, content), False)
                self.assertEqual(self.jobs.jobs[self.job_id].stage, "failed")
                # What was saved after the other server deleted it goes too
                self.assertIn(f'DROP TABLE IF EXISTS "csv_doc_{UUID(DOCUMENT).hex}";',
                              [c.args[0] for c in self.conn.execute.await_args_list])

    def test_only_a_file_in_progress_changes(self):
        """So a guest's upload is given back once, and the first reason stays."""
        self.assertIn("status = 'processing'", ingest_queue.COMPLETE_SQL)
        self.assertIn("d.status = 'processing'", usage.RETURN_GUEST_UPLOAD_SQL)
        self.assertIn("status = 'processing'", ingest_queue.FAIL_SQL)


class StartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_uploads_wait_until_interrupted_files_are_repaired(self):
        queue = IngestQueue()
        repair = AsyncMock(side_effect=[RuntimeError("db down"), RuntimeError("db down"), 1])
        with patch.object(ingest_queue, "REPAIR_RETRY_SECONDS", 0.01), self.assertLogs("uvicorn.error", level="ERROR"):
            task = asyncio.create_task(queue.open_after(repair))
            await asyncio.sleep(0)
            with self.assertRaises(LimitReached) as raised:
                queue.check_room()
            self.assertEqual(raised.exception.code, "busy")
            async with asyncio.timeout(1):
                await task
        self.assertEqual(repair.await_count, 3)
        queue.check_room()


class InterruptedTests(PipelineCase):
    async def fail_interrupted(self, *documents):
        self.db.fetch_all = AsyncMock(return_value=[
            {"id": UUID(int=number), "collection_id": UUID(COLLECTION), "type": kind} for number, kind in documents
        ])
        return await ingest_queue.fail_interrupted_documents()

    def statements(self):
        return [(" ".join(c.args[0].split()), *c.args[1:]) for c in self.conn.execute.await_args_list]

    async def test_interrupted_documents_are_marked_failed(self):
        self.assertEqual(await self.fail_interrupted((1, "pdf"), (2, "csv")), 2)
        self.assertIn("status = 'processing'", self.db.fetch_all.await_args.args[0])
        failed = [s for s in self.statements() if "status = 'failed'" in s[0]]
        self.assertEqual([s[1:] for s in failed], [
            ("The server restarted. Please upload the file again.", UUID(int=n)) for n in (1, 2)
        ])

    async def test_interrupted_document_loses_its_contents(self):
        """They may be incomplete, and a table that was never registered is found by nothing else."""
        await self.fail_interrupted((2, "csv"))
        statements = [s[0] for s in self.statements()]
        self.assertIn(f'DROP TABLE IF EXISTS "csv_doc_{UUID(int=2).hex}";', statements)
        for table in ("chunks", "document_pages", "insights", "csv_tables"):
            self.assertIn(f"DELETE FROM {table} WHERE document_id = $1;", statements)

    async def test_guest_gets_their_upload_back(self):
        await self.fail_interrupted((1, "pdf"))
        given_back = [c.args for c in self.conn.execute.await_args_list if c.args[0] == usage.RETURN_GUEST_UPLOAD_SQL]
        self.assertEqual(given_back, [(usage.RETURN_GUEST_UPLOAD_SQL, UUID(int=1))])

    async def test_one_failure_does_not_stop_the_rest(self):
        async def execute(sql, *args):
            if UUID(int=1) in args:
                raise RuntimeError("locked")

        self.conn.execute.side_effect = execute
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertEqual(await self.fail_interrupted((1, "pdf"), (2, "pdf")), 1)


if __name__ == "__main__":
    unittest.main()
