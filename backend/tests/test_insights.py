import json
import unittest

from app.models.csv_table import ColumnDefinition
from app.services.insights import csv_insight_queries, parse_pdf_insights, select_chunks
from app.services.pdf_parser import ExtractedChunk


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


if __name__ == "__main__":
    unittest.main()
