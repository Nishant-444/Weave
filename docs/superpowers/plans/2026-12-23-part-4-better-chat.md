# Part 4: Better Chat Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let users ask follow-up questions, and find exact names and codes that vector search misses.

**Architecture:** The existing routing request also rewrites a follow-up into a full question. Search combines vector and PostgreSQL full-text results by rank.

**Tech Stack:** FastAPI, PostgreSQL full-text search, pgvector 0.8+, React

**Spec:** `docs/superpowers/specs/2026-12-23-weave-roadmap-design.md`

**Before starting:** Finish Parts 1 and 3. Record a fresh evaluation score to compare with.

## Global Constraints

- No RAG frameworks, no ORM. Tests use `unittest`, with no network or database.
- Run backend tests from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Run frontend checks from `frontend/`: `pnpm lint` and `pnpm build`
- Commit directly to `main`. Never add `backend/.env`. Keep CRLF line endings in Python files.
- Every task follows the same cycle: write the listed tests, see them fail, implement, see all tests pass, commit.

## Design decisions

- **Rewriting shares the routing request.** Follow-ups cost nothing extra in collections with a CSV, and one extra request in PDF-only collections.
- **Combine results by rank (reciprocal rank fusion, `k = 60`)**, because vector and keyword scores are not comparable.
- **Keyword search matches any word, not all.** PostgreSQL's default requires every word, which full questions rarely satisfy.
- No re-ranking model: it would not fit on the free server planned in Part 5.

## Review Focus

1. A new topic after a long chat: old context must not change the question (Task 1).
2. The rewrite fails or returns nothing: use the original question (Task 1).
3. A question made only of common words: keyword search finds nothing and vector results still work (Task 3).
4. A small collection beside a very large one: still returns its best matches (Task 3).
5. Switching collection: the old conversation must not be sent (Task 2).

---

### Task 1: Understand follow-ups

**Files:** Modify `backend/app/models/chat.py`, `backend/app/services/query_router.py`, `backend/app/api/chat.py`; Test `backend/tests/test_query_router.py`

**Interfaces:** Produces `route_query(query: str, collection_id: str, history: Optional[List[ChatMessage]] = None) -> RoutingDecision`, with a new field `standalone_query: str`

- [ ] **Step 1: Tests**, patching `db` and `generate_llm_text`:
  - `test_follow_up_is_rewritten`: history about 2023 revenue, query "and in 2024?"; the engine receives the rewritten question.
  - `test_failed_rewrite_uses_original_query`, `test_blank_rewrite_uses_original_query`.
  - `test_pdf_only_without_history_makes_no_llm_request`.
  - `test_history_is_trimmed`: only the last 6 messages, 1,000 characters each, reach the prompt.
- [ ] **Step 2: Implement.** Call the LLM when the collection has CSV tables or there is history. The prompt says to return the question unchanged when it already stands alone. With no CSV tables, always route to `semantic`. `chat.py` passes `standalone_query` to both engines and includes it in the `routing` event.
- [ ] **Step 3: Commit** `feat: understand follow-up questions`

### Task 2: Send the conversation

**Files:** Modify `frontend/src/App.tsx`, `frontend/src/types/index.ts`, `frontend/src/components/ChatPanel.tsx`

- [ ] **Step 1: Send** the last 6 finished messages as `history: {role, content}[]`. Leave out failed answers: add `isError?: boolean` to `ChatMessage` and set it in both error paths.
- [ ] **Step 2: Clear the chat** when the active collection changes.
- [ ] **Step 3: Show the rewrite.** When it differs from what was typed, show "Searched for: ..." under the route badge, so a wrong rewrite is visible.
- [ ] **Step 4: Check** `pnpm lint` and `pnpm build`, then ask a follow-up in the browser.
- [ ] **Step 5: Commit** `feat: send chat history with questions`

### Task 3: Combined search

**Files:** Modify `backend/app/db/schema.py`, `backend/app/services/semantic_engine.py`; Create `backend/app/services/ranking.py`; Test `backend/tests/test_ranking.py`

**Interfaces:** Produces `fuse_rankings(rankings: List[List[str]], k: int = 60) -> List[str]`, best first; ties keep the order in which IDs first appear

- [ ] **Step 1: Tests**

```python
def test_item_in_both_lists_wins(self):
    self.assertEqual(fuse_rankings([["a", "b"], ["b", "c"]])[0], "b")

def test_one_empty_list_keeps_the_other_order(self):
    self.assertEqual(fuse_rankings([["a", "b"], []]), ["a", "b"])

def test_no_duplicates(self):
    self.assertEqual(sorted(fuse_rankings([["a", "b"], ["b", "a"]])), ["a", "b"])
```

- [ ] **Step 2: Schema.** Add to `chunks`: `search_vector tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED`, using `ADD COLUMN IF NOT EXISTS`, plus a GIN index.
- [ ] **Step 3: Search.** Fetch 20 results from each method, filtered by collection, then fuse and keep 8.
  - Keyword query, checked against the real database: `replace(plainto_tsquery('english', $1)::text, '&', '|')::tsquery`, ordered by `ts_rank_cd`.
  - Run the vector query in a transaction after `SET LOCAL hnsw.iterative_scan = strict_order`, so small collections still get full results.
- [ ] **Step 4: Compare.** Run the evaluation before and after. Keep the change only if the score does not drop, and record both scores in `evals/README.md`.
- [ ] **Step 5: Commit** `feat: combine keyword and vector search`

### Task 4: Test follow-ups

**Files:** Modify `backend/evals/cases.json`, `backend/evals/run.py`, `backend/evals/README.md`

- [ ] **Step 1:** Add an optional `history` field to cases, and 5 cases: 2 PDF follow-ups, 2 CSV follow-ups, 1 change of topic.
- [ ] **Step 2:** Run all 25, record the score, and commit `test: evaluate follow-up questions`.
