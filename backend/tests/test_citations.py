import unittest
from app.models.chat import Citation
from app.services.citations import cited_only

SOURCES = [
    Citation(id=i, document_id="d", source_file="f.pdf", type="pdf", page_num=i, snippet="s")
    for i in range(1, 13)
]


class CitedOnlyTests(unittest.TestCase):
    def ids(self, answer):
        return [c.id for c in cited_only(answer, SOURCES)]

    def test_formats(self):
        for answer, expected in [
            ("Fact [2]. Other [1].", [1, 2]),
            ("Grouped [1, 3].", [1, 3]),
            ("Groq style 【4†L1-L9】 and 【5】.", [4, 5]),
            ("Two digits [12].", [12]),
            ("Unknown [99].", []),
            ("No sources.", []),
        ]:
            with self.subTest(answer):
                self.assertEqual(self.ids(answer), expected)
