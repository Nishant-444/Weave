import csv
import json
import unittest
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pymupdf

from evals.scoring import contains, score

EVALS_DIR = Path(__file__).parent.parent / "evals"
CASES = json.loads((EVALS_DIR / "cases.json").read_text(encoding="utf-8"))

CASE = {
    "id": "example", "question": "How many shops?", "route": "semantic",
    "must_include": ["35"], "must_not_include": [],
    "source_file": "report.pdf", "page": 4,
}
CITATION = {"source_file": "report.pdf", "page_num": 4}


def check(answer, route="semantic", citations=(CITATION,), **changes):
    return score({**CASE, **changes}, answer, route, list(citations))


class ScoringTests(unittest.TestCase):
    def test_correct_answer_passes(self):
        self.assertEqual(check("There are **35** shops [1]."), [])

    def test_number_formats_match(self):
        for answer in ("$1,234.50", "1234.5", "1234.500", "1\u202f234.50", "It is 1,234.5."):
            with self.subTest(answer=answer):
                self.assertEqual(check(answer, must_include=["1234.50"]), [])

    def test_partial_number_does_not_match(self):
        for answer in ("351", "135", "3.35", "35.1", "35,000", "-35", "Q35"):
            with self.subTest(answer=answer):
                self.assertEqual(check(answer), ["missing: 35"])

    def test_citation_number_is_not_an_answer(self):
        for answer in ("Unknown [35].", "Unknown [3, 35].", "Unknown 【35†L1-L9】."):
            with self.subTest(answer=answer):
                self.assertEqual(check(answer), ["missing: 35"])

    def test_text_ignores_case_but_needs_whole_words(self):
        self.assertTrue(contains("The NORTH region", "North"))
        self.assertTrue(contains("Mara\u00a0Ellison\u2011Voss", "Mara Ellison-Voss"))
        self.assertFalse(contains("From northwind_sales.csv", "North"))

    def test_wrong_page_is_reported(self):
        failures = check("35", citations=[{"source_file": "report.pdf", "page_num": 5}])
        self.assertEqual(failures, ["no citation of report.pdf page 4"])

    def test_missing_source_is_reported(self):
        self.assertEqual(check("35", citations=[], page=None), ["no citation of report.pdf"])

    def test_wrong_route_is_reported(self):
        self.assertEqual(check("35", route="sql"), ["route was sql, expected semantic"])

    def test_invented_answer_fails_unanswerable_case(self):
        unanswerable = {
            "must_include": [], "must_not_include": ["Tokyo"], "source_file": None, "page": None,
        }
        self.assertEqual(check("It is in Tokyo.", **unanswerable), ["must not include: Tokyo"])
        self.assertEqual(check("The files do not say.", citations=[], **unanswerable), [])

    def test_empty_answer_fails_unanswerable_case(self):
        self.assertEqual(check(" ", must_include=[], source_file=None), ["empty answer"])


class CaseTests(unittest.TestCase):
    """The expected answers must match the sample files."""

    def test_case_counts(self):
        groups = Counter(case["id"].rsplit("-", 1)[0] for case in CASES)
        self.assertEqual(groups, {
            "pdf-fact": 8, "csv-calculation": 7, "csv-lookup": 2, "pdf-author": 1, "unanswerable": 2,
            "pdf-follow-up": 2, "csv-follow-up": 2, "pdf-topic-change": 1,
        })
        self.assertEqual(len({case["id"] for case in CASES}), 25)

    def test_history_does_not_give_away_the_answer(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                needs_history = "follow-up" in case["id"] or "topic-change" in case["id"]
                self.assertEqual(bool(case.get("history")), needs_history)
                for message in case.get("history", []):
                    self.assertFalse(any(contains(message["content"], text) for text in case["must_include"]))

    def test_pdf_answers_are_only_on_the_cited_page(self):
        with pymupdf.open(EVALS_DIR / "fixtures" / "northwind_report.pdf") as pdf:
            pages = [page.get_text() for page in pdf]
        self.assertEqual(len(pages), 8)
        for case in CASES:
            if case["id"].startswith("pdf-"):
                found = [
                    number for number, text in enumerate(pages, start=1)
                    if all(contains(text, expected) for expected in case["must_include"])
                ]
                self.assertEqual(found, [case["page"]], case["id"])

    def test_csv_answers_are_correct(self):
        with open(EVALS_DIR / "fixtures" / "northwind_sales.csv", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 250)
        for row in rows:
            for column in ("units", "revenue", "margin_pct"):
                row[column] = Decimal(row[column])

        def two_places(value):
            return str(value.quantize(Decimal("0.01"), ROUND_HALF_UP))

        def find(**filters):
            return [r for r in rows if all(r[column] == value for column, value in filters.items())]

        west = find(region="West")
        by_region = defaultdict(Decimal)
        for row in rows:
            by_region[row["region"]] += row["revenue"]
        best_region = max(by_region, key=by_region.get)
        [lookup_units] = find(region="South", product="Trail Helmet", quarter="2024-Q2")
        [follow_up_units] = find(region="South", product="Trail Helmet", quarter="2024-Q3")
        [lookup_revenue] = find(region="East", product="Cargo Rack", quarter="2025-Q1")

        self.assertEqual({c["id"]: c["must_include"] for c in CASES if c["id"].startswith("csv-")}, {
            "csv-calculation-1": [two_places(sum(r["revenue"] for r in rows))],
            "csv-calculation-2": [str(sum(r["units"] for r in rows))],
            "csv-calculation-3": [two_places(sum(r["revenue"] for r in west) / len(west))],
            "csv-calculation-4": [best_region, two_places(by_region[best_region])],
            "csv-calculation-5": [str(sum(r["margin_pct"] > 30 for r in rows))],
            "csv-calculation-6": [two_places(max(r["revenue"] for r in rows))],
            "csv-calculation-7": [two_places(sum(
                r["revenue"] for r in find(product="Alloy Pump", quarter="2024-Q4")
            ))],
            "csv-lookup-1": [str(lookup_units["units"])],
            "csv-lookup-2": [two_places(lookup_revenue["revenue"])],
            "csv-follow-up-1": [two_places(by_region["South"])],
            "csv-follow-up-2": [str(follow_up_units["units"])],
        })


if __name__ == "__main__":
    unittest.main()
