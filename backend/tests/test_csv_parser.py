import unittest
from app.services.csv_parser import parse_csv_bytes


def column(csv_text):
    cols, rows, _ = parse_csv_bytes(csv_text.encode())
    return cols[0].data_type, [r[cols[0].name] for r in rows]


class CsvTypeTests(unittest.TestCase):
    def test_decimals_after_row_100_are_kept(self):
        kind, values = column("amt\n" + "10\n" * 100 + "10.50\n" * 100)
        self.assertEqual(kind, "NUMERIC")
        self.assertEqual(sum(values), 2050)

    def test_late_text_value_makes_column_text(self):
        kind, values = column("amt\n" + "10\n" * 100 + "refunded\n")
        self.assertEqual(kind, "TEXT")
        self.assertEqual(values[-1], "refunded")

    def test_zero_one_column_is_numeric(self):
        self.assertEqual(column("sold\n1\n0\n1\n"), ("BIGINT", [1, 0, 1]))

    def test_yes_no_column_is_boolean(self):
        self.assertEqual(column("ok\nyes\nno\n"), ("BOOLEAN", [True, False]))

    def test_leading_zeros_are_preserved(self):
        self.assertEqual(column("zip\n00123\n04567\n"), ("TEXT", ["00123", "04567"]))

    def test_numbers_too_big_for_bigint_are_numeric(self):
        self.assertEqual(column("n\n9223372036854775808\n")[0], "NUMERIC")

    def test_large_numbers_stay_exact(self):
        _, values = column("n\n9223372036854775808\n0.1\n")
        self.assertEqual([str(v) for v in values], ["9223372036854775808", "0.1"])

    def test_infinity_is_text(self):
        self.assertEqual(column("n\n1.5\ninf\n"), ("TEXT", ["1.5", "inf"]))

    def test_weave_column_names_are_renamed(self):
        cols, _, _ = parse_csv_bytes(b"created_at,document_id,collection_id,_row_id\na,b,c,d\n")
        self.assertEqual(
            [c.name for c in cols],
            ["col_created_at", "col_document_id", "col_collection_id", "row_id"],
        )
