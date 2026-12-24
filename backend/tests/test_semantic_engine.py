import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from uuid import UUID

from app.services import semantic_engine
from app.services.semantic_engine import structural_intent

COLLECTION = UUID(int=999)


def chunk(number):
    return {
        "id": UUID(int=number), "document_id": UUID(int=0), "collection_id": COLLECTION, "source_file": "f.pdf",
        "type": "pdf", "page_num": number, "char_offset": 0, "content": f"chunk {number}",
    }


class FakeConnection:
    """Answers the vector and keyword queries from fixed lists of chunks."""

    def __init__(self, vector, keyword):
        self.results = {"<=>": vector, "@@": keyword}
        self.statements = []

    async def execute(self, sql):
        self.statements.append(sql)

    async def fetch(self, sql, *args):
        self.statements.append(sql)
        assert COLLECTION in args, "every search must be limited to the collection"
        [rows] = [rows for operator, rows in self.results.items() if operator in sql]
        return rows


class RetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def pages(self, vector, keyword):
        self.connection = FakeConnection([chunk(n) for n in vector], [chunk(n) for n in keyword])

        @asynccontextmanager
        async def transaction():
            yield self.connection

        with (
            patch.object(semantic_engine.db, "transaction", transaction),
            patch.object(semantic_engine.embedding_service, "embed_query", return_value=[0.0]),
        ):
            records, citations = await semantic_engine.retrieve_semantic_chunks("What is NWC-7731?", COLLECTION)
        self.assertEqual([c.page_num for c in citations], [r["page_num"] for r in records])
        return [r["page_num"] for r in records]

    async def test_keyword_match_missed_by_vector_search_is_found(self):
        pages = await self.pages(vector=range(1, 21), keyword=[50, 1])
        self.assertEqual(pages[:2], [1, 50])
        self.assertEqual(len(pages), 8)

    async def test_no_keyword_match_keeps_vector_results(self):
        self.assertEqual(await self.pages(vector=[3, 1, 2], keyword=[]), [3, 1, 2])

    async def test_iterative_scan_is_on_before_the_vector_search(self):
        await self.pages(vector=[1], keyword=[])
        statements = self.connection.statements
        setting = next(i for i, sql in enumerate(statements) if "hnsw.iterative_scan" in sql)
        search = next(i for i, sql in enumerate(statements) if "<=>" in sql)
        self.assertLess(setting, search)


class StructuralIntentTests(unittest.TestCase):
    def test_intents(self):
        for query, expected in [
            ("Who is the author?", "front_matter"),
            ("Who wrote this book?", "front_matter"),
            ("List all chapters", "outline"),
            ("Show the table of contents", "outline"),
            ("Who is the CEO of Apex?", None),
            ("What is the sodium content?", None),
        ]:
            with self.subTest(query):
                self.assertEqual(structural_intent(query), expected)
