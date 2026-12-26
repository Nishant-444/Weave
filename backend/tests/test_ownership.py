"""Nobody can read, change or detect another person's data through the API."""
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import asyncpg
from fastapi import HTTPException
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from app.api import chat, ingest
from app.core import auth, ownership
from app.core.auth import current_caller
from app.core.config import get_settings
from app.core.database import db
from app.main import app
from app.services.job_manager import job_manager
from tests.helpers import OTHER, OWNER, fake_transaction, sign_in

COLLECTION = "11111111-1111-1111-1111-111111111111"
DOCUMENT = "22222222-2222-2222-2222-222222222222"
# What works without signing in
OPEN_PATHS = {
    ("GET", "/"), ("GET", "/health"), ("GET", "/api/health"), ("POST", "/guest"), ("POST", "/api/guest"),
    ("POST", "/webhooks/clerk"), ("POST", "/api/webhooks/clerk"),
}
CSV = {"file": ("f.csv", b"x\n1\n")}

# Every endpoint that needs an ID, with a complete request
WITH_ID = [
    ("GET", f"/collections/{COLLECTION}", {}),
    ("DELETE", f"/collections/{COLLECTION}", {}),
    ("GET", f"/collections/{COLLECTION}/messages", {}),
    ("DELETE", f"/collections/{COLLECTION}/messages", {}),
    ("GET", f"/documents?collection_id={COLLECTION}", {}),
    ("GET", f"/insights?collection_id={COLLECTION}", {}),
    ("POST", "/upload", {"data": {"collection_id": COLLECTION}, "files": CSV}),
    ("POST", "/chat", {"json": {"query": "test?", "collection_id": COLLECTION}}),
    ("GET", f"/document/{DOCUMENT}/text", {}),
    ("GET", f"/document/{DOCUMENT}/csv-schema", {}),
    ("GET", f"/document/{DOCUMENT}/csv-preview", {}),
    ("DELETE", f"/document/{DOCUMENT}", {}),
]
WITHOUT_ID = [
    ("GET", "/collections", {}), ("POST", "/collections", {"json": {"name": "New"}}),
    ("GET", "/guest", {}), ("POST", "/guest/claim", {}),
]


def api_routes():
    """Every route of the app. app.routes itself hides the ones of included routers."""
    return [route for route in iter_route_contexts(app.routes) if getattr(route, "dependant", None)]


def depends_on(dependant, function):
    return any(d.call is function or depends_on(d, function) for d in dependant.dependencies)


class OwnershipCase(unittest.TestCase):
    """A database where OWNER has one collection with one document, and everyone else has nothing."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.conn, transaction = fake_transaction(fetch=[])

        async def fetch_one(sql, *args):
            if OWNER.owner_id not in args:
                return None
            return {
                "id": args[0], "collection_id": UUID(COLLECTION), "name": "Sales", "description": None,
                "created_at": datetime.now(timezone.utc), "filename": "f.csv", "type": "csv", "total_pages": 1,
                "is_sample": False,
            }

        self.fetch_one = AsyncMock(side_effect=fetch_one)
        self.fetch_all = AsyncMock(return_value=[])
        self.execute = AsyncMock()
        self.route_query = AsyncMock()
        self.claim = AsyncMock()
        self.start_csv = Mock()
        for target, name, mock in [
            (db, "fetch_one", self.fetch_one),
            (db, "fetch_all", self.fetch_all),
            (db, "fetch_val", AsyncMock(return_value=0)),
            (db, "execute", self.execute),
            (db, "transaction", transaction),
            (chat, "route_query", self.route_query),
            (chat, "claim_question", self.claim),
            (ingest, "process_csv_document", self.start_csv),
            (get_settings(), "local_user_id", None),  # the local .env may set it
        ]:
            patcher = patch.object(target, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def assert_untouched(self):
        for mock in (self.execute, self.conn.execute, self.route_query, self.claim, self.start_csv, self.fetch_all):
            mock.assert_not_called()


class SignedOutTests(OwnershipCase):
    def test_every_route_needs_a_caller(self):
        paths = {route.path for route in api_routes()}
        self.assertIn("/chat", paths)
        self.assertIn("/api/chat", paths)
        for route in api_routes():
            is_open = {(method, route.path) for method in route.methods} <= OPEN_PATHS
            with self.subTest(route.path, methods=route.methods):
                self.assertIs(depends_on(route.dependant, current_caller), not is_open)

    def test_requests_below_cover_every_route(self):
        tested = {(method, path.split("?")[0]) for method, path, _ in WITH_ID + WITHOUT_ID}
        tested.add(("GET", "/ingest/progress/{job_id}"))
        routes = {(m, r.path) for r in api_routes() for m in r.methods}
        for method, path in routes:
            if (method, path) in OPEN_PATHS or path.startswith("/api/"):
                continue
            with self.subTest(method=method, path=path):
                filled = path.replace("{collection_id}", COLLECTION).replace("{document_id}", DOCUMENT)
                self.assertIn((method, filled), tested)

    def test_no_token_returns_401(self):
        requests = WITH_ID + WITHOUT_ID + [("GET", "/ingest/progress/some-job", {})]
        for method, path, body in requests:
            for prefix in ("", "/api"):
                with self.subTest(method=method, path=prefix + path):
                    response = self.client.request(method, prefix + path, **body)
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.json()["detail"], "Please sign in.")
        self.assert_untouched()
        self.fetch_one.assert_not_called()


class SlowUploadTests(unittest.IsolatedAsyncioTestCase):
    """A token lasts 60 seconds, and a large file can take longer than that to arrive."""

    async def upload(self, identify):
        """Send an upload, and return the status and the order of what the server did."""
        order, sent = [], []
        body = (b'--x\r\nContent-Disposition: form-data; name="collection_id"\r\n\r\n' + b"nope\r\n--x\r\n"
                b'Content-Disposition: form-data; name="file"; filename="f.csv"\r\n\r\nx\r\n--x--\r\n')

        async def receive():
            order.append("body")
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            sent.append(message)

        async def check(request):
            order.append("caller")
            return identify()

        scope = {
            "type": "http", "method": "POST", "path": "/upload", "raw_path": b"/upload", "query_string": b"",
            "headers": [(b"content-type", b"multipart/form-data; boundary=x"), (b"content-length", b"%d" % len(body))],
            "http_version": "1.1", "scheme": "http", "server": ("test", 80), "client": ("test", 1), "root_path": "",
        }
        with patch.object(auth, "identify", check):
            await app(scope, receive, send)
        return sent[0]["status"], order

    async def test_caller_is_checked_once_before_the_file_arrives(self):
        status, order = await self.upload(lambda: OWNER)
        self.assertEqual(status, 400)  # the malformed collection ID, so the request was read in full
        self.assertEqual(order[0], "caller")
        self.assertEqual(order.count("caller"), 1)

    async def test_a_strangers_file_is_never_read(self):
        def refuse():
            raise HTTPException(status_code=401)

        self.assertEqual(await self.upload(refuse), (401, ["caller"]))


class OtherOwnerTests(OwnershipCase):
    def test_someone_elses_id_returns_404(self):
        sign_in(self, OTHER)
        for method, path, body in WITH_ID:
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path, **body)
                self.assertEqual(response.status_code, 404)
                noun = "Document" if "/document/" in path else "Collection"
                self.assertEqual(response.json()["detail"], f"{noun} not found.")
        self.assert_untouched()

    def test_someone_elses_upload_progress_returns_404(self):
        job_id = job_manager.create_job(DOCUMENT, OWNER.owner_id)
        self.addCleanup(job_manager.jobs.pop, job_id)
        sign_in(self, OTHER)
        theirs = self.client.get(f"/ingest/progress/{job_id}")
        missing = self.client.get("/ingest/progress/no-such-job")
        self.assertEqual((theirs.status_code, theirs.json()), (404, missing.json()))
        self.assertTrue(job_manager.is_owner(job_id, OWNER.owner_id))

    def test_malformed_id_returns_400(self):
        sign_in(self)
        for method, path, body in WITH_ID:
            with self.subTest(method=method, path=path):
                path = path.replace(COLLECTION, "nope").replace(DOCUMENT, "nope")
                body = {**body}
                for kind in ("data", "json"):
                    if kind in body:
                        body[kind] = {**body[kind], "collection_id": "nope"}
                self.assertEqual(self.client.request(method, path, **body).status_code, 400)
        self.assert_untouched()

    def test_malformed_chat_request_is_not_counted_as_a_server_error(self):
        sign_in(self)
        with self.assertNoLogs("uvicorn.error", level="ERROR"):
            self.client.post("/chat", json={"query": "test?", "collection_id": "nope"})


class OwnerTests(OwnershipCase):
    def setUp(self):
        super().setUp()
        sign_in(self)

    def test_owner_can_use_their_own(self):
        for method, path in [
            ("GET", f"/collections/{COLLECTION}"), ("GET", f"/documents?collection_id={COLLECTION}"),
            ("GET", f"/insights?collection_id={COLLECTION}"), ("GET", f"/document/{DOCUMENT}/text"),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.request(method, path).status_code, 200)
        self.assertEqual(self.client.delete(f"/document/{DOCUMENT}").status_code, 204)
        self.assertEqual(self.client.delete(f"/collections/{COLLECTION}").status_code, 204)

    def test_deleting_a_document_drops_its_csv_table(self):
        self.conn.fetch.return_value = [{"table_name": "csv_doc_a"}]
        self.assertEqual(self.client.delete(f"/document/{DOCUMENT}").status_code, 204)
        self.assertEqual([call.args for call in self.conn.execute.call_args_list], [
            # A CSV being registered at the same moment waits for this lock
            ("SELECT 1 FROM collections WHERE id = $1 FOR NO KEY UPDATE;", UUID(COLLECTION)),
            ('DROP TABLE IF EXISTS "csv_doc_a";',),
            ("DELETE FROM documents WHERE id = $1;", UUID(DOCUMENT)),
        ])
        # A restart while a CSV is loading leaves its table out of csv_tables
        query = self.conn.fetch.call_args.args[0]
        self.assertIn("UNION SELECT 'csv_doc_' || replace(id::text, '-', '') FROM documents", query)

    def test_upload_goes_to_the_requested_collection(self):
        self.conn.fetchval.return_value = 0
        self.conn.fetchrow.return_value = {"id": UUID(DOCUMENT)}
        with patch.object(ingest.ingest_queue, "submit"):
            response = self.client.post("/upload", data={"collection_id": COLLECTION}, files=CSV)
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["collection_id"], COLLECTION)
        job_id = response.json()["job_id"]
        self.addCleanup(job_manager.jobs.pop, job_id)
        self.assertTrue(job_manager.is_owner(job_id, OWNER.owner_id))
        self.assertFalse(job_manager.is_owner(job_id, OTHER.owner_id))

    def test_documents_needs_a_collection(self):
        self.assertEqual(self.client.get("/documents").status_code, 422)
        self.assert_untouched()

    def test_upload_needs_a_collection(self):
        self.assertEqual(self.client.post("/upload", files=CSV).status_code, 422)
        self.assert_untouched()

    def test_chat_needs_a_collection(self):
        self.assertEqual(self.client.post("/chat", json={"query": "test?"}).status_code, 422)
        self.assert_untouched()

    def test_new_collection_belongs_to_the_caller(self):
        self.assertEqual(self.client.post("/collections", json={"name": "Sales"}).status_code, 201)
        [call] = self.fetch_one.call_args_list
        self.assertIn("INSERT INTO collections (name, description, owner_id)", call.args[0])
        self.assertEqual(call.args[1:], ("Sales", None, OWNER.owner_id))

    def test_duplicate_name_for_one_owner_returns_400(self):
        self.fetch_one.side_effect = asyncpg.UniqueViolationError("duplicate key")
        response = self.client.post("/collections", json={"name": "sales"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("sales", response.json()["detail"])


class QueryTests(OwnershipCase, unittest.IsolatedAsyncioTestCase):
    async def test_queries_filter_by_owner(self):
        await ownership.get_collection(COLLECTION, OWNER)
        await ownership.get_document(DOCUMENT, OWNER)
        for call, row_id in zip(self.fetch_one.call_args_list, (COLLECTION, DOCUMENT), strict=True):
            self.assertIn("owner_id = $2", call.args[0])
            self.assertEqual(call.args[1:], (UUID(row_id), OWNER.owner_id))

        sign_in(self)
        self.client.get("/collections")
        self.assertIn("owner_id = $1", self.fetch_all.call_args.args[0])
        self.assertEqual(self.fetch_all.call_args.args[1:], (OWNER.owner_id,))

    async def test_ownership_functions_refuse_strangers(self):
        for load, row_id in ((ownership.get_collection, COLLECTION), (ownership.get_document, DOCUMENT)):
            with self.assertRaises(HTTPException) as raised:
                await load(row_id, OTHER)
            self.assertEqual(raised.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
