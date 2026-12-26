import unittest
from app.services.sql_guard import SqlNotAllowed, guard_select

ALLOWED = {"csv_doc_a", "csv_doc_b"}

ACCEPTED = [
    'SELECT SUM("revenue") FROM "csv_doc_a"',
    "SELECT region, ROUND(AVG(x), 2) FROM csv_doc_a WHERE region ILIKE '%no%' GROUP BY 1 LIMIT 3;",
    "WITH t AS (SELECT * FROM csv_doc_a) SELECT COUNT(*) FROM t",
    "SELECT TO_CHAR(d::date, 'YYYY') FROM csv_doc_a",
    "SELECT 'please update the list' FROM csv_doc_a",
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

    def test_reports_every_table_used(self):
        _, tables = guard_select("SELECT 1 FROM csv_doc_a UNION SELECT 2 FROM csv_doc_b", ALLOWED)
        self.assertEqual(tables, ALLOWED)
