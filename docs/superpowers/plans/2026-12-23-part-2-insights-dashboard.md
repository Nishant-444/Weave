# Part 2: Insights Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After an upload, show key numbers as cards, each linked to its source.

**Architecture:** PDF insights use one LLM request, and code then checks every value against the source text. CSV insights are calculated in SQL with no LLM. Both are saved in an `insights` table and shown above the chat.

**Tech Stack:** FastAPI, asyncpg, Gemini/Groq through `app.llm`, React

**Spec:** `docs/superpowers/specs/2026-12-23-weave-roadmap-design.md`

**Before starting:** Finish Part 1. This plan uses its column types, `fetch_all_readonly` and citations.

## Global Constraints

- No RAG frameworks, no ORM. Tests use `unittest`, with no network or database.
- Run backend tests from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Run frontend checks from `frontend/`: `pnpm lint` and `pnpm build`
- Commit directly to `main`. Never add `backend/.env`. Keep CRLF line endings in Python files.
- Every task follows the same cycle: write the listed tests, see them fail, implement, see all tests pass, commit.

## Design decisions

- **A PDF value is kept only if it appears in the chunk it came from.** The LLM picks what matters; it cannot invent a number.
- **CSV insights use no LLM**, unlike PRD 3.4, because SQL is exact and free.
- **Failure never breaks an upload.** The document still completes, with no cards.
- At most 6 insights per document.

## Review Focus

1. The LLM returns a number that is not in the text: dropped (Task 2).
2. The LLM returns invalid JSON or fails: the upload still completes (Task 3).
3. ID, year or ZIP columns: never totalled (Task 2).
4. A CSV with no numeric columns: shows only the row count (Task 2).
5. Switching collection quickly: never shows the previous collection's cards (Task 4).

---

### Task 1: Storage and endpoint

**Files:** Modify `backend/app/db/schema.py`, `backend/app/api/__init__.py`; Create `backend/app/models/insight.py`, `backend/app/api/insights.py`; Test `backend/tests/test_insights_api.py`

**Interfaces:** Produces
- `Insight(document_id: str, source_file: str, type: Literal["pdf","sql_query"], metric: str, value: str, page_num: Optional[int], snippet: str, sql_query: Optional[str])`
- `GET /insights?collection_id=<uuid>` returning `List[Insight]`

- [ ] **Step 1: Tests.** With `db.fetch_all` patched: `test_returns_insights_for_collection`; `test_invalid_collection_id_returns_400`.
- [ ] **Step 2: Table.** `insights(id UUID PK, document_id UUID, collection_id UUID, position INT, metric TEXT, value TEXT, type TEXT, page_num INT NULL, snippet TEXT, sql_query TEXT NULL, created_at TIMESTAMPTZ)`. Use the same composite foreign key to `documents(id, collection_id) ON DELETE CASCADE` as `chunks`, and an index on `collection_id`.
- [ ] **Step 3: Endpoint.** Join `documents` for `source_file`. Newest document first, then `position`.
- [ ] **Step 4: Commit** `feat: add insights storage and endpoint`

### Task 2: Create the insights

**Files:** Create `backend/app/services/insights.py`; Test `backend/tests/test_insights.py`

**Interfaces:** Produces
- `select_chunks(chunks: List[ExtractedChunk], max_chars: int = 16000) -> List[ExtractedChunk]`
- `parse_pdf_insights(raw: str, chunks: List[ExtractedChunk]) -> List[dict]` with keys `metric`, `value`, `page_num`, `snippet`
- `csv_insight_queries(table: str, columns: List[ColumnDefinition]) -> List[Tuple[str, str]]`, giving `(metric, sql)`

- [ ] **Step 1: Tests**

```python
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
        '[{"metric": "Revenue", "value": "2 mill", "source": 1}]',
        "not json",
    ):
        with self.subTest(raw):
            self.assertEqual(parse_pdf_insights(raw, chunks), [])

def test_csv_metrics(self):
    cols = [ColumnDefinition(name=n, original_name=n, data_type=t) for n, t in [
        ("customer_id", "BIGINT"), ("year", "BIGINT"), ("revenue", "NUMERIC"),
        ("margin_pct", "NUMERIC"), ("region", "TEXT")]]
    self.assertEqual([m for m, _ in csv_insight_queries("csv_doc_a", cols)],
                     ["Rows", "Total revenue", "Average margin_pct"])
```

  Also `test_select_chunks_prefers_digits_and_respects_limit`, and `test_at_most_six_insights` for both PDF and CSV.
- [ ] **Step 2: Implement**
  - `select_chunks`: chunks containing a digit first, ranked by digit count, then returned in page order. 16,000 characters keeps the backup within Groq's limit of 8,000 tokens a minute.
  - `parse_pdf_insights`: strip Markdown fences. Compare after collapsing whitespace. The value must not start or end inside a longer word or number. Snippet: up to 280 characters around the value.
  - `csv_insight_queries`: skip columns with a name part of `id`, `year`, `zip`, `phone` or `code`. Average those with `rate`, `pct`, `percent`, `margin`, `ratio`, `price`, `score` or `age`; total the rest. Round to 2 decimals.
- [ ] **Step 3: Commit** `feat: extract verified insights`

### Task 3: Run it after each upload

**Files:** Modify `backend/app/services/insights.py`, `ingest_pipeline.py`, `csv_ingest_pipeline.py`, `backend/app/models/job.py`; Test `backend/tests/test_insights.py`

**Interfaces:** Produces `async save_pdf_insights(document_id, collection_id, chunks) -> int` and `async save_csv_insights(document_id, collection_id, table, columns) -> int`, returning the number saved.

- [ ] **Step 1: Tests**, patching `db` and `generate_llm_text`: `test_llm_failure_returns_zero`; `test_pdf_uses_one_llm_request`; `test_csv_uses_no_llm_request`; `test_reprocessing_replaces_old_insights`.
- [ ] **Step 2: Implement.** Add the stage `extracting_insights` at 92%, before the document is marked completed. Catch and log every error in the two `save_` functions. The prompt numbers the chunks from 1, asks for up to 6 metrics as JSON, and says to copy each value exactly.
- [ ] **Step 3: Commit** `feat: create insights during ingestion`

### Task 4: Cards

**Files:** Create `frontend/src/components/InsightCards.tsx`; Modify `frontend/src/App.tsx`, `frontend/src/types/index.ts`

**Interfaces:** `InsightCards({ insights, onOpen }: { insights: Insight[]; onOpen: (citation: Citation) => void })`

```
[ Revenue        ] [ Total revenue ] [ Rows      ]  ->
[ $4.2 million   ] [ 351.00        ] [ 3         ]
[ report.pdf p.4 ] [ sales.csv     ] [ sales.csv ]
```

- [ ] **Step 1: Build.** One horizontally scrolling row above the chat; render nothing when empty. Cards are `<button>` elements that open the existing `CitationModal`. Add `extracting_insights` to the stage type and display it as "Extracting insights".
- [ ] **Step 2: Load** when the collection changes, an upload finishes or a document is deleted. Clear the cards first, and ignore responses for a collection that is no longer active.
- [ ] **Step 3: Check.** `pnpm lint` and `pnpm build` pass. In the browser: a PDF and a CSV both produce cards, each opens the right source, and deleting a document removes its cards.
- [ ] **Step 4: Commit** `feat: show insight cards`
