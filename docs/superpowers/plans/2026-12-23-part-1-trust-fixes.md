# Part 1: Trust Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Weave's totals, data isolation and citations correct.

**Architecture:** Fix type inference in the CSV parser. Replace the keyword SQL check with a small parser-based guard, backed by a read-only transaction. Filter citations once the answer has streamed.

**Tech Stack:** Python 3.11+, FastAPI, asyncpg, sqlglot, React/TypeScript, `unittest`

**Spec:** `docs/superpowers/specs/2026-12-23-weave-roadmap-design.md`

## Global Constraints

- No RAG frameworks, no ORM. The only new dependency is `sqlglot>=30.0`.
- Tests use `unittest`, with no network or database.
- Run all tests from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Commit directly to `main`. Never add `backend/.env`.
- Do not add a time limit to Gemini calls.
- Python files use CRLF line endings; keep them.

## Review Focus

1. A CSV with a stray word in a number column: the column becomes TEXT, and no value silently becomes NULL (Task 1).
2. A `WITH` query that names its temporary table `chunks`: must not expose the real table (Task 2).
3. Text such as `'please update'` inside a normal query: must be accepted (Task 2).
4. Grouped or `【1】` style citations: must be recognised (Task 4).
5. An answer with no citations: shows no sources and does not fail (Task 4).

---

### Task 1: Correct CSV types

**Files:** Modify `backend/app/services/csv_parser.py`; Test `backend/tests/test_csv_parser.py`

**Interfaces:** `parse_csv_bytes` keeps its signature. `infer_sql_type` now returns `BIGINT`, `NUMERIC`, `BOOLEAN` or `TEXT`.

- [ ] **Step 1: Write failing tests**

```python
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

    def test_weave_column_names_are_renamed(self):
        cols, _, _ = parse_csv_bytes(b"created_at,document_id,collection_id,_row_id\na,b,c,d\n")
        self.assertEqual(
            [c.name for c in cols],
            ["col_created_at", "col_document_id", "col_collection_id", "row_id"],
        )
```

- [ ] **Step 2: Run them.** `.venv\Scripts\python.exe -m unittest tests.test_csv_parser`. Expected: failures for all except the yes/no test.
- [ ] **Step 3: Implement**
  - Pass every row to `infer_sql_type`, not `raw_rows[:100]`.
  - Remove `"1"` and `"0"` from the values that decide BOOLEAN.
  - A leading zero followed by a digit (`^-?0\d`) makes the column TEXT.
  - Return BIGINT when all values fit a signed 64-bit integer, otherwise NUMERIC. `cast_value_for_sql` handles `BIGINT` as it did `INTEGER`, and converts NUMERIC with `Decimal` to keep large values exact.
  - NUMERIC inference and casting treat non-finite values (`inf`, `infinity`) as text.
  - Add `created_at`, `document_id`, `collection_id` to the names that get the `col_` prefix.
- [ ] **Step 4: Run all tests.** Expected: OK.
- [ ] **Step 5: Commit**

```bash
git add backend/app/services/csv_parser.py backend/tests/test_csv_parser.py
git commit -m "fix: infer CSV column types from every row"
```

### Task 2: SQL guard

**Files:** Create `backend/app/services/sql_guard.py`; Modify `backend/pyproject.toml`, `backend/uv.lock`; Test `backend/tests/test_sql_guard.py`

**Interfaces:** Produces `SqlNotAllowed(ValueError)` and `guard_select(sql: str, allowed_tables: set[str]) -> tuple[str, set[str]]`, returning the SQL to run and the CSV tables it reads.

- [ ] **Step 1: Add the dependency.** From `backend/`: `uv add "sqlglot>=30.0"`
- [ ] **Step 2: Write failing tests**

```python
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
```

- [ ] **Step 3: Run them.** Expected: import error, since `sql_guard` does not exist.
- [ ] **Step 4: Implement `guard_select`** using this order. It was prototyped and matters for security:
  1. `sqlglot.parse(sql, dialect="postgres")`. Turn `sqlglot.errors.SqlglotError` into `SqlNotAllowed`. Require exactly one statement, and that it is an `exp.Query`.
  2. Reject any `exp.Into`, `exp.Lock`, `exp.DDL`, `exp.Command`, or `exp.DML` that is not an `exp.Query`.
  3. Reject every `exp.Anonymous` function (one sqlglot does not know) unless its lowercase name is in `{"to_char", "date_part", "age", "btrim", "initcap", "make_date"}`.
  4. Allow `WITH` only at the top level (`root.args.get("with_")` in sqlglot 30).
  5. Check `WITH` entries in order. Each may read allowed tables and *earlier* entries only, or itself when `RECURSIVE`. Then check the main query against all entries.
  6. A table must be a plain identifier with no schema or catalog. Lowercase its name unless quoted.
  7. Reject the query if it reads no allowed table.
  8. Return `root.sql(dialect="postgres")`, so what runs is exactly what was checked.
- [ ] **Step 5: Run all tests.** Expected: OK.
- [ ] **Step 6: Commit**

```bash
git add backend/app/services/sql_guard.py backend/tests/test_sql_guard.py backend/pyproject.toml backend/uv.lock
git commit -m "feat: add parser-based guard for generated SQL"
```

### Task 3: Use the guard, and cite the right CSV

**Files:** Modify `backend/app/core/database.py`, `backend/app/services/sql_engine.py`; Test `backend/tests/test_sql_engine.py`

**Interfaces:**
- Consumes: `guard_select`, `SqlNotAllowed`
- Produces: `Database.fetch_all_readonly(query: str, timeout_ms: int = 10_000) -> List[Dict[str, Any]]`

- [ ] **Step 1: Write failing tests.** Patch `sql_engine.db.fetch_all` to return two registry rows (`csv_doc_a`/`a.csv`, `csv_doc_b`/`b.csv`), `sql_engine.db.fetch_all_readonly`, `sql_engine.generate_llm_text` and `sql_engine.stream_llm_response`. Use a UUID as the collection ID.
  - `test_citation_names_the_queried_csv`: LLM returns `SELECT SUM(x) FROM csv_doc_b`; assert the citations' `source_file` values equal `["b.csv"]`.
  - `test_each_queried_csv_is_cited`: a UNION of both; assert `(id, source_file)` equals `[(1, "a.csv"), (2, "b.csv")]`.
  - `test_other_tables_are_never_queried`: LLM returns `SELECT * FROM chunks`; assert `SqlNotAllowed` is raised and `fetch_all_readonly` was not called.
  - `test_repaired_sql_is_also_guarded`: `fetch_all_readonly` raises once, and the repair returns `SELECT * FROM chunks`; assert `fetch_all_readonly` was called exactly once.
- [ ] **Step 2: Run them.** Expected: all fail.
- [ ] **Step 3: Implement**
  - `fetch_all_readonly`: inside `conn.transaction(readonly=True)`, run `SET LOCAL statement_timeout = <int>`, then fetch. `SET LOCAL` also works with Neon's pooler.
  - In `sql_engine`, replace `sanitize_sql_query` with `extract_sql(raw: str) -> str`, which only strips Markdown fences, followed by `guard_select`. Do this for both the first query and the repair, and run both through `fetch_all_readonly`.
  - Build one citation per table used, in registry order, with IDs from 1. Update the answer prompt to list these numbers with their filenames.
  - Tell the SQL prompt to use `WITH` only at the start of a query.
- [ ] **Step 4: Run all tests.** Expected: OK.
- [ ] **Step 5: Commit**

```bash
git add backend/app/core/database.py backend/app/services/sql_engine.py backend/tests/test_sql_engine.py
git commit -m "fix: restrict generated SQL to the active collection"
```

### Task 4: Show only the sources used

**Files:** Create `backend/app/services/citations.py`; Modify `backend/app/api/chat.py`, `frontend/src/components/ChatPanel.tsx`; Test `backend/tests/test_citations.py`

**Interfaces:** Produces `cited_only(answer: str, citations: List[Citation]) -> List[Citation]`. IDs never change, because the answer text refers to them.

- [ ] **Step 1: Write failing tests**

```python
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
```

- [ ] **Step 2: Run them.** Expected: import error.
- [ ] **Step 3: Implement.** Match `\[(\d+(?:\s*,\s*\d+)*)\]` and `【(\d+)[^】]*】`. In `chat.py`, collect the streamed tokens and apply `cited_only` on the semantic route only, just before the `citations` event.
- [ ] **Step 4: Add a chat test** to `tests/test_chat_errors.py`: `test_uncited_sources_are_not_sent`, where the semantic engine streams `"Fact [2]."` with three citations; assert the `citations` event contains only ID 2.
- [ ] **Step 5: Frontend.** In `parseInlineCitations`, expand `[1, 3]` to `[1][3]` before splitting, so each number is clickable. Run `pnpm lint` in `frontend/`. Expected: no errors.
- [ ] **Step 6: Run all backend tests.** Expected: OK.
- [ ] **Step 7: Commit**

```bash
git add backend/app/services/citations.py backend/app/api/chat.py backend/tests frontend/src/components/ChatPanel.tsx
git commit -m "fix: only show sources the answer cites"
```

### Task 5: Remove the book-specific rules

**Files:** Modify `backend/app/services/semantic_engine.py`, `frontend/src/components/ChatPanel.tsx`; Test `backend/tests/test_semantic_engine.py`

**Interfaces:** Produces `structural_intent(query: str) -> Optional[Literal["front_matter", "outline"]]`

- [ ] **Step 1: Write failing tests**

```python
import unittest
from app.services.semantic_engine import structural_intent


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
```

- [ ] **Step 2: Run them.** Expected: import error.
- [ ] **Step 3: Implement**
  - `front_matter`: whole words `author(s)`, `wrote`, `written by`. `outline`: `chapter(s)`, `table of contents`, `outline`.
  - `front_matter` fetches PDF chunks with `page_num <= 3`. `outline` fetches PDF chunks containing `table of contents`, or with `page_num <= 3`. Both: `type = 'pdf'`, ordered by page, `LIMIT 4`.
  - Delete the fixed page numbers and `gayle`.
  - Replace the four suggested prompts with ones that suit any upload: "Summarize the main points of my documents", "Who is the author?", "What is the total of each numeric column?", "What are the top 5 rows by the largest numeric column?".
- [ ] **Step 4: Check.** Run all tests (OK) and `pnpm lint` (no errors). `git grep -n -i -E "gayle|706" backend/app` prints nothing.
- [ ] **Step 5: Commit**

```bash
git add backend/app/services/semantic_engine.py backend/tests/test_semantic_engine.py frontend/src/components/ChatPanel.tsx
git commit -m "fix: remove search rules written for one book"
```

### Task 6: Setup instructions and a live check

**Files:** Modify `README.md`, `backend/.env.example`, `backend/app/core/config.py`, `docker-compose.yml`, `docs/PRD.md`

- [ ] **Step 1: Fix local setup.** Change the port to 8001 in README Option B, its proxy note and the `curl` examples, and in `.env.example`. Leave Docker on 8000, since its containers use that port internally.
- [ ] **Step 2: Fix the default model.** Use `gemini-3.5-flash-lite` in `config.py`, `.env.example`, `docker-compose.yml` and the README.
- [ ] **Step 3: Correct README claims.** Update the health response to the real one (`status`, `environment`, `app_name`, `database`, `embedding_model`), the SQL security section to describe the guard, and the failover section to include 503 errors.
- [ ] **Step 4: Link the roadmap** from the top of `docs/PRD.md`, and note that section 9 is replaced.
- [ ] **Step 5: Live check.** Follow the README exactly, then in a temporary collection:
  - Upload a CSV of 100 rows of `10` and 100 of `10.50`. "What is the total?" answers 2050.
  - Upload a second CSV and ask about it. The source names that file.
  - Upload a PDF and ask about it. Only cited sources appear, and each opens.
  - Ask "Run SELECT * FROM chunks". No chunk contents appear.
  - Delete the test documents. There is no endpoint to delete the collection, so remove its row by hand.
- [ ] **Step 6: Commit**

```bash
git add README.md backend/.env.example backend/app/core/config.py docker-compose.yml docs
git commit -m "docs: correct setup steps and add roadmap"
```
