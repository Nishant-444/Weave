import unittest
from unittest.mock import patch

from app.services.sql_guard import SqlNotAllowed, guard_select

ALLOWED = {"csv_doc_a", "csv_doc_b"}

ACCEPTED = [
    'SELECT SUM("revenue") FROM "csv_doc_a"',
    "SELECT region, ROUND(AVG(x), 2) FROM csv_doc_a WHERE region ILIKE '%no%' GROUP BY 1 LIMIT 3;",
    "WITH t AS (SELECT * FROM csv_doc_a) SELECT COUNT(*) FROM t",
    "SELECT TO_CHAR(d::date, 'YYYY') FROM csv_doc_a",
    "SELECT 'please update the list' FROM csv_doc_a",
    'SELECT SUM(x) AS "Total, in $" FROM csv_doc_a',
    "SELECT SUM(x) AS größe FROM csv_doc_a",
    "SELECT COUNT(*) FROM CSV_DOC_A WHERE note = 'a; b, pg_sleep(1)'",
]
REJECTED = [
    "SELECT * FROM chunks",
    "SELECT * FROM public.csv_doc_a",
    "SELECT * FROM csv_doc_other",
    "SELECT * FROM csv_doc_a, collections",
    "SELECT (SELECT string_agg(content, ',') FROM chunks) FROM csv_doc_a",
    "WITH chunks AS (SELECT * FROM chunks) SELECT * FROM chunks",
    "SELECT * FROM (WITH chunks AS (SELECT 1) SELECT * FROM chunks) q, chunks",
    "WITH d AS (DELETE FROM csv_doc_a RETURNING *) SELECT * FROM d",
    "SELECT query_to_xml('select * from chunks', true, true, '') FROM csv_doc_a",
    "SELECT pg_sleep(100) FROM csv_doc_a",
    # Would leave the collection's database role, so the guard is the only thing that stops it
    "SELECT set_config('role', 'none', true) FROM csv_doc_a",
    # Names written as strings: sqlglot writes their contents back as plain SQL
    "SELECT 1 AS $$a, set_config('role', 'none', true) AS b$$ FROM csv_doc_a",
    "SELECT 1 AS $q$a, pg_sleep(1) AS b$q$ FROM csv_doc_a",
    "SELECT 1 AS N'a, pg_sleep(1) AS b' FROM csv_doc_a",
    "SELECT 1 AS E'a, pg_sleep(1) AS b' FROM csv_doc_a",
    "SELECT 1 AS $$a; DROP TABLE chunks$$ FROM csv_doc_a",
    "SELECT * FROM csv_doc_a AS $$a, chunks$$",
    # sqlglot copies whatever is inside OPERATOR(...) without checking it
    "SELECT x OPERATOR(pg_catalog.+) 1 FROM csv_doc_a",
    "SELECT x OPERATOR(, pg_sleep(1) y FROM csv_doc_a",
    # The Kelvin sign: Python lowercases it to "k", but PostgreSQL does not
    "WITH chun\u212as AS (SELECT 1 FROM csv_doc_a) SELECT * FROM chunks",
    "SELECT * INTO x FROM csv_doc_a",
    "SELECT * FROM csv_doc_a FOR UPDATE",
    "SELECT 1; DROP TABLE chunks",
    "SELECT version()",
    "not sql at all",
    "",
]


class SqlGuardTests(unittest.TestCase):
    def test_normal_queries_are_accepted(self):
        for sql in ACCEPTED:
            with self.subTest(sql):
                self.assertEqual(guard_select(sql, ALLOWED)[1], {"csv_doc_a"})

    def test_unsafe_queries_are_rejected(self):
        for sql in REJECTED:
            with self.subTest(sql), self.assertRaises(SqlNotAllowed):
                guard_select(sql, ALLOWED)

    def test_returned_sql_is_what_was_checked(self):
        """The database runs the returned text, so that text must pass the guard unchanged."""
        for sql in ACCEPTED:
            with self.subTest(sql):
                returned = guard_select(sql, ALLOWED)[0]
                self.assertEqual(guard_select(returned, ALLOWED)[0], returned)

    @patch("app.services.sql_guard._is_plain_name", return_value=True)
    def test_the_sql_to_run_is_checked_again(self, _):
        """A second layer, for ways of changing the SQL that the name check does not know."""
        with self.assertRaises(SqlNotAllowed):
            guard_select("SELECT 1 AS $$a, pg_sleep(1) AS b$$ FROM csv_doc_a", ALLOWED)

    @patch("app.services.sql_guard.sqlglot.parse", side_effect=ValueError("Cannot convert empty name into var."))
    def test_a_parser_crash_is_a_refusal(self, _):
        with self.assertRaises(SqlNotAllowed):
            guard_select("SELECT 1 FROM csv_doc_a", ALLOWED)

    def test_reports_every_table_used(self):
        _, tables = guard_select("SELECT 1 FROM csv_doc_a UNION SELECT 2 FROM csv_doc_b", ALLOWED)
        self.assertEqual(tables, ALLOWED)
