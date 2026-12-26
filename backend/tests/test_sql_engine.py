import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from app.services import sql_engine

COLLECTION_ID = UUID("11111111-1111-1111-1111-111111111111")


def registry_row(letter):
    return {
        "table_name": f"csv_doc_{letter}",
        "document_id": UUID(int=ord(letter)),
        "column_definitions": [{"name": "x", "original_name": "X", "data_type": "BIGINT"}],
        "filename": f"{letter}.csv",
    }


class SqlEngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fetch_readonly = AsyncMock(return_value=[{"sum": 5}])
        self.generate = AsyncMock()
        self.stream = Mock()
        for target, name, mock in [
            (sql_engine.db, "fetch_all", AsyncMock(return_value=[registry_row("a"), registry_row("b")])),
            (sql_engine.db, "fetch_all_readonly", self.fetch_readonly),
            (sql_engine, "generate_llm_text", self.generate),
            (sql_engine, "stream_llm_response", self.stream),
        ]:
            patcher = patch.object(target, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def ask(self, *generated_sql):
        self.generate.side_effect = generated_sql
        return await sql_engine.stream_sql_aggregation("total?", COLLECTION_ID)

    async def test_citation_names_the_queried_csv(self):
        _, citations = await self.ask("```sql\nSELECT SUM(x) FROM csv_doc_b\n```")
        self.assertEqual([c.source_file for c in citations], ["b.csv"])
        self.assertEqual(citations[0].document_id, str(UUID(int=ord("b"))))

    async def test_each_queried_csv_is_cited(self):
        _, citations = await self.ask("SELECT x FROM csv_doc_b UNION SELECT x FROM csv_doc_a")
        self.assertEqual([(c.id, c.source_file) for c in citations], [(1, "a.csv"), (2, "b.csv")])
        answer_prompt = self.stream.call_args.args[0]
        self.assertIn("[1] a.csv", answer_prompt)
        self.assertIn("[2] b.csv", answer_prompt)

    async def test_other_tables_are_never_queried(self):
        with self.assertLogs("uvicorn.error", level="WARNING"):
            tokens, citations = await self.ask("SELECT * FROM chunks")
        self.assertEqual(([t async for t in tokens], citations), ([sql_engine.REFUSED_MESSAGE], []))
        self.fetch_readonly.assert_not_called()

    async def test_repaired_sql_is_also_guarded(self):
        self.fetch_readonly.side_effect = RuntimeError("bad column")
        with self.assertLogs("uvicorn.error", level="WARNING"):
            await self.ask("SELECT y FROM csv_doc_a", "SELECT * FROM chunks")
        self.assertEqual(self.fetch_readonly.call_count, 1)

    async def test_repaired_sql_is_run_and_cited(self):
        self.fetch_readonly.side_effect = [RuntimeError("bad column"), [{"x": 1}]]
        with self.assertLogs("uvicorn.error", level="WARNING"):
            _, citations = await self.ask("SELECT y FROM csv_doc_a", "SELECT x FROM csv_doc_b")
        self.assertEqual([c.source_file for c in citations], ["b.csv"])

    async def test_ai_sql_runs_as_the_collection_role(self):
        self.fetch_readonly.side_effect = [RuntimeError("bad column"), [{"x": 1}]]
        with self.assertLogs("uvicorn.error", level="WARNING"):
            await self.ask("SELECT y FROM csv_doc_a", "SELECT x FROM csv_doc_a")
        roles = [call.args[1:] for call in self.fetch_readonly.call_args_list]
        self.assertEqual(roles, [("weave_c_" + "1" * 32,)] * 2)

    async def test_failed_repair_does_not_show_the_database_error(self):
        self.fetch_readonly.side_effect = RuntimeError("db.internal refused")
        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            tokens, citations = await self.ask("SELECT y FROM csv_doc_a", "SELECT z FROM csv_doc_a")
        answer = "".join([token async for token in tokens])
        self.assertIn("could not", answer)
        self.assertNotIn("db.internal", answer)
        self.assertEqual(citations, [])
        self.assertIn("db.internal refused", "\n".join(logs.output))

    async def test_llm_failure_during_repair_is_an_error_not_an_answer(self):
        self.fetch_readonly.side_effect = RuntimeError("bad column")
        with (
            self.assertLogs("uvicorn.error", level="WARNING"),
            self.assertRaisesRegex(RuntimeError, "429 quota"),
        ):
            await self.ask("SELECT y FROM csv_doc_a", RuntimeError("429 quota"))
