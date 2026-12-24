# Part 3: Quality Checks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure Weave's accuracy, and run the tests on every push.

**Architecture:** A small script asks a running Weave 20 questions about two sample files and scores the answers in code. GitHub runs only the free checks: unit tests, type check and build.

**Tech Stack:** Python `unittest` and `httpx`, GitHub Actions

**Spec:** `docs/superpowers/specs/2026-12-23-weave-roadmap-design.md`

**Before starting:** Finish Part 1. Part 2 is optional.

## Global Constraints

- No RAG frameworks, no ORM. Tests use `unittest`, with no network or database.
- Run backend tests from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Run frontend checks from `frontend/`: `pnpm lint` and `pnpm build`
- Commit directly to `main`. Never add `backend/.env`. Keep CRLF line endings in Python files.
- Every task follows the same cycle: write the listed tests, see them fail, implement, see all tests pass, commit.

## Design decisions

- **The sample files are invented for this project**, so there are no copyright or privacy problems and every answer is known.
- **Scoring is done in code, not by an LLM.** It is free and gives the same result for the same answer.
- **The 20 questions do not run on GitHub.** One run takes about 50 LLM requests, and it would need your API keys there.
- Because you push straight to `main`, a failing check shows a red cross but cannot block the push.

## Review Focus

1. Quota runs out partway: the run is reported as incomplete, not as a low score (Task 3).
2. The script crashes: its temporary collection is still deleted (Task 3).
3. `1,234.50` and `1234.5`: count as the same number (Task 2).
4. Expected `35`, answer `351`: must not count as correct (Task 2).
5. Deleting `Default`, or a collection with CSV tables: the first is refused, the second leaves no tables behind (Task 1).

---

### Task 1: Delete a collection

**Files:** Modify `backend/app/api/collections.py`; Test `backend/tests/test_collections_api.py`

**Interfaces:** Produces `DELETE /collections/{collection_id}` returning 204

- [ ] **Step 1: Tests**, with `db` patched: `test_drops_csv_tables_then_collection`; `test_default_collection_returns_400`; `test_unknown_collection_returns_404`.
- [ ] **Step 2: Implement** in one `db.transaction()`: read table names from `csv_tables`, drop them, then delete the collection. The rest cascades.
- [ ] **Step 3: Commit** `feat: delete a collection and its data`

### Task 2: Questions and scoring

**Files:** Create `backend/evals/__init__.py`, `make_fixtures.py`, `cases.json`, `scoring.py`, `fixtures/northwind_report.pdf`, `fixtures/northwind_sales.csv` (all in `backend/evals/`); Test `backend/tests/test_eval_scoring.py`

**Interfaces:** Produces
- A case: `{"id", "question", "route", "must_include": [str], "must_not_include": [str], "source_file": str | null, "page": int | null}`
- `score(case: dict, answer: str, route: str, citations: list[dict]) -> list[str]`, returning failure reasons; empty means passed

- [ ] **Step 1: Fixtures.** `make_fixtures.py` uses a fixed random seed:
  - PDF: 8 pages about a fictional company, with one distinct fact per page, a contents page and a named author.
  - CSV: 250 rows with region, product, quarter, units, revenue and margin_pct. Revenue has whole numbers in rows 1–100 and decimals after, to catch the Part 1 bug.
- [ ] **Step 2: Write 20 cases:** 8 PDF facts, 7 CSV calculations, 2 CSV lookups, 1 author question, 2 whose answers are not in the files. Compute expected CSV values with Python's `csv` and `decimal`, not with Weave.
- [ ] **Step 3: Scoring tests:** `test_number_formats_match`; `test_partial_number_does_not_match`; `test_wrong_page_is_reported`; `test_wrong_route_is_reported`; `test_invented_answer_fails_unanswerable_case`.
- [ ] **Step 4: Implement `score`.** Compare numbers as `Decimal`, and text without regard to case. For the two unanswerable cases, `must_include` is empty and `must_not_include` lists plausible invented answers.
- [ ] **Step 5: Commit** `test: add evaluation questions and scoring`

### Task 3: Runner

**Files:** Create `backend/evals/run.py`, `backend/evals/README.md`; Modify `backend/pyproject.toml` (add `httpx` as a dev dependency); Test `backend/tests/test_eval_runner.py`

**Interfaces:** `python -m evals.run --base-url http://localhost:8001 --delay 5`. Exit code 0: finished; 2: incomplete.

- [ ] **Step 1: Tests**, using `httpx.MockTransport`: `test_collection_is_deleted_when_a_question_crashes`; `test_error_event_marks_run_incomplete`.
- [ ] **Step 2: Implement.** Create collection `eval-<timestamp>`, upload both files, wait for `done`, ask the questions one at a time, then delete the collection in `finally`. Print one line per case and totals for PDF, CSV and unanswerable. Save results to `backend/evals/results/<timestamp>.json`, ignored by Git.
- [ ] **Step 3: Record a baseline** in `evals/README.md`: date, model and score. Record whatever it is, and list failed cases.
- [ ] **Step 4: Commit** `test: add evaluation runner and baseline score`

### Task 4: GitHub checks

**Files:** Create `.github/workflows/ci.yml`; Modify `README.md`

- [ ] **Step 1: Two jobs** on pushes and pull requests to `main`, with `permissions: contents: read`:
  - `backend`: Python 3.12 with `uv`; `uv sync --frozen`; `uv run python -m unittest discover -s tests -t .`. Set dummy `DATABASE_URL` and `GEMINI_API_KEY` values.
  - `frontend`: Node 22 with pnpm 10; `pnpm install --frozen-lockfile`; `pnpm lint`; `pnpm build`.
- [ ] **Step 2: Commit** `ci: run tests and type checks`, push, and confirm both jobs pass.
- [ ] **Step 3: README.** Add the status badge and baseline score, then commit `docs: add quality results`.
