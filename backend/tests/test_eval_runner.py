import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import httpx

from evals import run

HISTORY = [{"role": "user", "content": "How many shops?"}, {"role": "assistant", "content": "35 [1]"}]

CASES = [
    {
        "id": "pdf-fact-1", "question": "How many shops?", "route": "semantic", "must_include": ["35"],
        "must_not_include": [], "source_file": "northwind_report.pdf", "page": 4,
    },
    {
        "id": "csv-lookup-1", "question": "How many units?", "route": "sql", "must_include": ["7"],
        "must_not_include": [], "source_file": "northwind_sales.csv", "page": None,
        "history": HISTORY,
    },
]


def sse(*events):
    # sse-starlette separates lines with \r\n, and sends comments to keep the connection open
    lines = [": ping", ""]
    for event, data in events:
        lines += [f"event: {event}", f"data: {json.dumps(data)}", ""]
    return httpx.Response(200, text="\r\n".join(lines) + "\r\n", headers={"content-type": "text/event-stream"})


def answer_events(route, text, source_file, page):
    return [
        ("routing", {"route": route, "reason": "test"}),
        ("token", {"token": text[:1]}),
        ("token", {"token": text[1:]}),
        ("citations", {"citations": [{"source_file": source_file, "page_num": page}]}),
        ("done", {"status": "completed", "route": route}),
    ]


GOOD_ANSWERS = [
    sse(*answer_events("semantic", "35 [1]", "northwind_report.pdf", 4)),
    sse(*answer_events("sql", "7 [1]", "northwind_sales.csv", None)),
]


class RunnerTests(unittest.TestCase):
    def run_evals(self, chat_replies, ingest_stage="done"):
        """Run against a fake Weave. Each chat reply is a response, or an exception to raise."""
        self.requests = []
        self.histories = []
        replies = iter(chat_replies)

        def handler(request):
            self.requests.append(f"{request.method} {request.url.path}")
            if request.url.path == "/collections":
                return httpx.Response(201, json={"id": "col-1"})
            if request.url.path == "/upload":
                self.assertIn(b"col-1", request.read())
                return httpx.Response(202, json={"job_id": "job-1", "collection_id": "col-1"})
            if request.url.path == "/ingest/progress/job-1":
                return sse(
                    ("progress", {"stage": "parsing", "error": None}),
                    ("progress", {"stage": ingest_stage, "error": "bad file"}),
                )
            if request.url.path == "/chat":
                body = json.loads(request.read())
                self.assertEqual(body["collection_id"], "col-1")
                self.histories.append(body["history"])
                reply = next(replies)
                if isinstance(reply, Exception):
                    raise reply
                return reply
            return httpx.Response(204)

        self.output = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as folder,
            httpx.Client(transport=httpx.MockTransport(handler), base_url="http://weave") as client,
            redirect_stdout(self.output),
        ):
            try:
                return run.run(client, CASES, delay=0, results_dir=Path(folder))
            finally:
                self.saved = [json.loads(p.read_text(encoding="utf-8")) for p in Path(folder).glob("*.json")]

    def assert_collection_deleted(self):
        self.assertEqual(self.requests[-1], "DELETE /collections/col-1")

    def test_finished_run_is_scored_and_saved(self):
        self.assertEqual(self.run_evals(GOOD_ANSWERS), 0)
        self.assertEqual(self.requests.count("POST /upload"), 2)
        self.assertIn("Total: 2/2", self.output.getvalue())
        [saved] = self.saved
        self.assertTrue(saved["complete"])
        self.assertEqual([r["answer"] for r in saved["results"]], ["35 [1]", "7 [1]"])
        for result in saved["results"]:
            self.assertLessEqual(result["seconds_to_first_token"], result["seconds"])
        self.assertEqual(set(saved["ingest_seconds"]), set(run.FIXTURES))
        self.assertIn("sql: median", self.output.getvalue())
        self.assert_collection_deleted()

    def test_history_is_sent_and_the_searched_question_is_saved(self):
        follow_up = sse(
            ("routing", {"route": "sql", "reason": "test", "standalone_query": "How many units in 2024?"}),
            *answer_events("sql", "7 [1]", "northwind_sales.csv", None)[1:],
        )
        self.run_evals([GOOD_ANSWERS[0], follow_up])
        self.assertEqual(self.histories, [[], HISTORY])
        self.assertEqual(self.saved[0]["results"][1]["searched_for"], "How many units in 2024?")

    def test_wrong_answer_still_finishes(self):
        wrong = sse(*answer_events("semantic", "36 [1]", "northwind_report.pdf", 4))
        self.assertEqual(self.run_evals([wrong, GOOD_ANSWERS[1]]), 0)
        self.assertIn("missing: 35", self.output.getvalue())
        self.assertIn("Total: 1/2", self.output.getvalue())

    def test_collection_is_deleted_when_a_question_crashes(self):
        with self.assertRaises(ZeroDivisionError):
            self.run_evals([ZeroDivisionError()])
        self.assert_collection_deleted()

    def test_error_event_marks_run_incomplete(self):
        quota = sse(("routing", {"route": "semantic", "reason": "test"}), ("error", {"error": "429 quota"}))
        self.assertEqual(self.run_evals([GOOD_ANSWERS[0], quota]), 2)
        self.assertIn("INCOMPLETE", self.output.getvalue())
        self.assertIn("429 quota", self.output.getvalue())
        self.assertNotIn("Total:", self.output.getvalue())
        self.assertFalse(self.saved[0]["complete"])
        self.assert_collection_deleted()

    def test_failed_request_marks_run_incomplete(self):
        for reply in (httpx.Response(500, text="Internal Server Error"), httpx.ReadTimeout("slow")):
            with self.subTest(reply=reply):
                self.assertEqual(self.run_evals([reply]), 2)
                self.assert_collection_deleted()

    def test_answer_without_done_event_marks_run_incomplete(self):
        self.assertEqual(self.run_evals([sse(("token", {"token": "35"}))]), 2)

    def test_failed_ingestion_marks_run_incomplete(self):
        self.assertEqual(self.run_evals([], ingest_stage="failed"), 2)
        self.assertIn("bad file", self.output.getvalue())
        self.assert_collection_deleted()


if __name__ == "__main__":
    unittest.main()
