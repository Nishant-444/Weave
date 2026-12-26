import json
import unittest
from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from uuid import UUID

from app.models.csv_table import ColumnDefinition
from app.models.job import JobProgressEvent
from app.services import csv_ingest_pipeline, ingest_pipeline, insights
from app.services.insights import csv_insight_queries, parse_pdf_insights, select_chunks
from app.services.pdf_parser import ExtractedChunk, ExtractedPage


def column(name, data_type="NUMERIC", original_name=None):
    return ColumnDefinition(name=name, original_name=original_name or name, data_type=data_type)


class SelectChunksTests(unittest.TestCase):
    def test_select_chunks_prefers_digits_and_respects_limit(self):
        words = ExtractedChunk(1, 0, "no numbers")
        few = ExtractedChunk(2, 0, "only 1 num")
        many = ExtractedChunk(3, 0, "1234567890")
        self.assertEqual(select_chunks([words, few, many], max_chars=20), [few, many])
        self.assertEqual(select_chunks([words, few, many], max_chars=10), [many])
        self.assertEqual(select_chunks([words, few, many]), [words, few, many])


class ParsePdfInsightsTests(unittest.TestCase):
    def values(self, text, value):
        raw = json.dumps([{"metric": "M", "value": value, "source": 1}])
        return [i["value"] for i in parse_pdf_insights(raw, [ExtractedChunk(1, 0, text)])]

    def test_keeps_value_found_in_its_chunk(self):
        chunks = [ExtractedChunk(4, 0, "Revenue grew to $4.2 million in 2024.")]
        raw = '[{"metric": "Revenue", "value": "$4.2 million", "source": 1}]'
        self.assertEqual(parse_pdf_insights(raw, chunks), [{
            "metric": "Revenue", "value": "$4.2 million", "page_num": 4,
            "snippet": "Revenue grew to $4.2 million in 2024.",
        }])

    def test_drops_untrusted_items(self):
        chunks = [ExtractedChunk(4, 0, "Revenue grew to $4.2 million.")]
        for raw in (
            '[{"metric": "Revenue", "value": "$9 million", "source": 1}]',
            '[{"metric": "Revenue", "value": "$4.2 million", "source": 7}]',
            '[{"metric": "Revenue", "value": "$4.2 million", "source": 0}]',
            '[{"metric": "Revenue", "value": "2 mill", "source": 1}]',
            '[{"metric": "", "value": "$4.2 million", "source": 1}]',
            '[{"metric": "Revenue", "value": "", "source": 1}]',
            '[{"metric": "Revenue"}, "text", null]',
            '{"metric": "Revenue"}',
            "not json",
        ):
            with self.subTest(raw):
                self.assertEqual(parse_pdf_insights(raw, chunks), [])

    def test_drops_values_whose_meaning_was_cut_off(self):
        for text, value in [
            ("Revenue was $4.2 million", "$4.2"),
            ("Margin was 12%", "12"),
            ("Sales were 1,200 units", "200"),
            ("Sales were 1,200 units", "1"),
            ("Growth was -5% overall", "5%"),
        ]:
            with self.subTest(text=text, value=value):
                self.assertEqual(self.values(text, value), [])

    def test_accepts_fences_line_breaks_and_later_matches(self):
        raw = '```json\n[{"metric": "Users", "value": "3 million", "source": 1}]\n```'
        self.assertEqual(len(parse_pdf_insights(raw, [ExtractedChunk(1, 0, "Reached 3\nmillion users")])), 1)
        self.assertEqual(self.values("In 2012 there were 12 offices.", "12"), ["12"])

    def test_long_text_gives_short_snippet_around_value(self):
        chunk = ExtractedChunk(1, 0, "word " * 200 + "total 42 units " + "word " * 200)
        snippet = parse_pdf_insights('[{"metric": "T", "value": "42", "source": 1}]', [chunk])[0]["snippet"]
        self.assertLessEqual(len(snippet), 280)
        self.assertIn("total 42 units", snippet)

    def test_at_most_six_insights(self):
        raw = json.dumps([{"metric": f"M{i}", "value": "42", "source": 1} for i in range(9)])
        self.assertEqual(len(parse_pdf_insights(raw, [ExtractedChunk(1, 0, "It is 42.")])), 6)


class CsvInsightQueriesTests(unittest.TestCase):
    def metrics(self, *columns):
        return [m for m, _ in csv_insight_queries("csv_doc_a", list(columns))]

    def test_csv_metrics(self):
        cols = [column(n, t) for n, t in [
            ("customer_id", "BIGINT"), ("year", "BIGINT"), ("revenue", "NUMERIC"),
            ("margin_pct", "NUMERIC"), ("region", "TEXT")]]
        self.assertEqual(self.metrics(*cols), ["Rows", "Total revenue", "Average margin_pct"])

    def test_csv_sql(self):
        queries = csv_insight_queries("csv_doc_a", [column("revenue"), column("units", "BIGINT"), column("price")])
        self.assertEqual([sql for _, sql in queries], [
            'SELECT COUNT(*) AS value FROM "csv_doc_a"',
            'SELECT ROUND(SUM("revenue"), 2) AS value FROM "csv_doc_a"',
            'SELECT SUM("units") AS value FROM "csv_doc_a"',
            'SELECT ROUND(AVG("price"), 2) AS value FROM "csv_doc_a"',
        ])

    def test_original_header_decides_when_the_column_name_lost_detail(self):
        self.assertEqual(
            self.metrics(column("customerid", "BIGINT", "CustomerID"), column("growth", "NUMERIC", "Growth (%)")),
            ["Rows", "Average Growth (%)"],
        )

    def test_no_numeric_columns_gives_only_row_count(self):
        self.assertEqual(self.metrics(column("region", "TEXT"), column("active", "BOOLEAN")), ["Rows"])

    def test_at_most_six_insights(self):
        self.assertEqual(len(self.metrics(*[column(f"amount_{c}") for c in "abcdefgh"])), 6)


DOCUMENT_ID = "22222222-2222-2222-2222-222222222222"
COLLECTION_ID = "11111111-1111-1111-1111-111111111111"


class SaveInsightsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []  # database writes, in order
        self.generate = AsyncMock(return_value='[{"metric": "Users", "value": "42", "source": 1}]')
        self.fetch = AsyncMock(return_value=[{"value": Decimal("1234.50")}])

        async def execute(sql, *args):
            self.calls.append((sql.split()[0], args))

        async def execute_many(sql, records):
            self.calls.append((sql.split()[0], records))

        for target, name, mock in [
            (insights.db, "execute", execute),
            (insights.db, "execute_many", execute_many),
            (insights.db, "fetch_all_readonly", self.fetch),
            (insights, "generate_llm_text", self.generate),
            (insights, "check_daily_ai_requests", AsyncMock()),
        ]:
            patcher = patch.object(target, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def save_pdf(self):
        return await insights.save_pdf_insights(DOCUMENT_ID, COLLECTION_ID, [ExtractedChunk(7, 0, "We have 42 users.")])

    async def save_csv(self):
        return await insights.save_csv_insights(DOCUMENT_ID, COLLECTION_ID, "csv_doc_a", [column("revenue")])

    async def test_pdf_uses_one_llm_request(self):
        self.assertEqual(await self.save_pdf(), 1)
        self.assertEqual(self.generate.call_count, 1)
        self.assertIn("[1]\nWe have 42 users.", self.generate.call_args.args[0])

    async def test_csv_uses_no_llm_request(self):
        self.assertEqual(await self.save_csv(), 2)
        self.generate.assert_not_called()
        self.assertEqual({call.args[1:] for call in self.fetch.call_args_list}, {("weave_c_" + "1" * 32,)})
        total = self.calls[-1][1][1]
        self.assertIn("1,234.50", total)
        self.assertIn('SELECT ROUND(SUM("revenue"), 2) AS value FROM "csv_doc_a"', total)

    async def test_llm_failure_returns_zero(self):
        self.generate.side_effect = RuntimeError("LLM down")
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertEqual(await self.save_pdf(), 0)

    async def test_csv_query_failure_returns_zero(self):
        self.fetch.side_effect = RuntimeError("timeout")
        with self.assertLogs("uvicorn.error", level="ERROR"):
            self.assertEqual(await self.save_csv(), 0)

    async def test_reprocessing_replaces_old_insights(self):
        for save in (self.save_pdf, self.save_csv):
            self.calls.clear()
            await save()
            self.assertEqual([c[0] for c in self.calls], ["DELETE", "INSERT"])
            self.assertEqual(self.calls[0][1], (UUID(DOCUMENT_ID),))


class PipelineStageTests(unittest.IsolatedAsyncioTestCase):
    """Insights are created before the document is marked completed, so the cards are ready at 'done'."""

    async def run_pipeline(self, module, save_name, process, file_bytes):
        order = []

        async def fetch_val(sql, *args):
            if "status = 'completed'" in sql:
                order.append("completed")
            return args[0]

        async def emit(**event):
            order.append(event["stage"])

        async def save(*args):
            order.append("saved")
            return 1

        @asynccontextmanager
        async def transaction():
            yield AsyncMock()

        with (
            patch.object(module.db, "transaction", transaction),
            patch.object(module.db, "execute", AsyncMock()),
            patch.object(module.db, "fetch_val", fetch_val),
            patch.object(module.db, "execute_many", AsyncMock()),
            patch.object(module.job_manager, "emit_event", emit),
            patch.object(module.embedding_service, "embed_texts", lambda texts: [[0.0]] * len(texts)),
            patch.object(module, save_name, save),
        ):
            await process(DOCUMENT_ID, COLLECTION_ID, "file", file_bytes, "job")
        return order[-4:]

    async def test_pdf_pipeline(self):
        with patch.object(ingest_pipeline, "extract_pdf_text_by_pages", return_value=[ExtractedPage(1, "42 users")]):
            order = await self.run_pipeline(
                ingest_pipeline, "save_pdf_insights", ingest_pipeline.process_pdf_document, b"")
        self.assertEqual(order, ["extracting_insights", "saved", "completed", "done"])

    async def test_csv_pipeline(self):
        order = await self.run_pipeline(
            csv_ingest_pipeline, "save_csv_insights", csv_ingest_pipeline.process_csv_document, b"x\n1\n")
        self.assertEqual(order, ["extracting_insights", "saved", "completed", "done"])

    def test_job_event_accepts_the_new_stage(self):
        JobProgressEvent(job_id="j", document_id="d", stage="extracting_insights", progress_percent=92, message="m")


if __name__ == "__main__":
    unittest.main()
