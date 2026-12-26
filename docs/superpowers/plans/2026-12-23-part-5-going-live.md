# Part 5: Going Live Implementation Plan

**Status:** Replaced by `2026-12-26-accounts-step-4-launch.md`. Tasks 1-4 were built on 2026-12-24; Task 5 will not be done from this plan.

**Goal:** Put a safe, read-only demo of Weave at a public link, at no cost.

**Architecture:** Vercel hosts the frontend, Render's free plan the backend, and a separate Neon database the demo data. Demo mode blocks every change, and limits on questions protect the AI quota.

**Tech Stack:** fastembed (ONNX), FastAPI, Render, Vercel, Neon

**Spec:** `docs/superpowers/specs/2026-12-23-weave-roadmap-design.md`

## Global Constraints

- No RAG frameworks, no ORM. Tests use `unittest`, with no network or database.
- Run backend tests from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Run frontend checks from `frontend/`: `pnpm lint` and `pnpm build`
- Commit directly to `main`. Never add `backend/.env`. Keep CRLF line endings in Python files.
- Every task follows the same cycle: write the listed tests, see them fail, implement, see all tests pass, commit.

## Design decisions

- **Read-only demo, no login.** Employers can try it immediately. You add documents by running Weave on your computer against the demo database.
- **A separate demo database**, because everything in it is public.
- **Replace `sentence-transformers` with `fastembed`.** Render's free server has 512 MB. The whole backend now peaks at 404 MB on Linux and 280 MB on Windows, with matching vectors (cosine at least 0.999 on 5 samples). Existing documents do not need uploading again.
- **Limit questions overall, not per visitor.** Visitor addresses can be faked, and the shared quota is what needs protecting.
- **Count days in Pacific time**, when Gemini's daily quota resets.
- Hugging Face Spaces was ruled out: Docker apps there now need a paid plan.

**If Weave is for real users instead, do not use this plan as is.** It would need accounts, per-user data and a restricted database role, and so a new design.

## Review Focus

1. The server is asleep: the page says it is waking up and retries (Task 4).
2. The daily limit is reached: a clear message, not a technical error (Task 3).
3. Two questions at the same moment: both are counted (Task 3).
4. Someone calls the API directly: changes are still blocked (Task 2).
5. An internal failure: no database or provider details are shown (Task 3).

## Added while building

- The embedding model is loaded only once, even if a question arrives during startup.
- `CORS_ORIGINS` accepts a plain address. Before, only a JSON list worked, and anything else stopped the server from starting.
- A failed SQL query no longer shows the database error.
- Demo mode refuses requests over 1 MB, because the whole request is held in memory.

**Still open:** if the server falls asleep while the page is open, the next question can hang or fail without the waking notice.

---

### Task 1: Fit in 512 MB

**Files:** Modify `backend/app/services/embedding.py`, `backend/app/core/config.py`, `backend/pyproject.toml`, `backend/uv.lock`, `backend/Dockerfile`; Test `backend/tests/test_embedding.py`

**Interfaces:** `embed_texts` and `embed_query` keep their signatures

- [x] **Step 1: Save reference vectors** from the current library for 5 sentences to `backend/tests/data/embeddings.json`, before changing anything.
- [x] **Step 2: Test** `test_vectors_match_previous_library`: cosine similarity of at least 0.999 for each. Skip when `WEAVE_MODEL_TESTS` is not `1`, because it downloads the model.
- [x] **Step 3: Replace** `sentence-transformers` and `torch` with `fastembed`, and remove the PyTorch index from `pyproject.toml`. Use model `sentence-transformers/all-MiniLM-L6-v2`, batch size 8, and keep vectors normalised. Accept the old short name `all-MiniLM-L6-v2` from existing `.env` files. Download the model during the Docker build into a fixed cache folder.
- [x] **Step 4: Measure the whole backend** while it answers a PDF and a CSV question. Continue only if it peaks under 450 MB; otherwise stop and choose paid hosting or a hosted embedding service.
- [x] **Step 5: Commit** `perf: use a lighter embedding library`

### Task 2: Read-only mode

**Files:** Create `backend/app/core/demo.py`; Modify `backend/app/core/config.py`, `backend/app/main.py`, `backend/app/models/health.py`, `backend/app/api/health.py`; Test `backend/tests/test_demo_mode.py`

**Interfaces:** Setting `demo_mode: bool = False`; `/health` gains `demo_mode: bool`

- [x] **Step 1: Tests**, using FastAPI's `TestClient` without startup: with demo mode on, `POST /upload`, `POST /collections`, `DELETE /document/{id}`, `DELETE /collections/{id}` and the same paths under `/api` return 403; `POST /chat` and `GET` requests are not blocked. With it off, nothing is blocked.
- [x] **Step 2: Implement as middleware** that allows `GET`, `HEAD`, `OPTIONS` and `POST /chat` only. New endpoints are then blocked by default. CORS headers must still be present on 403 responses.
- [x] **Step 3: Commit** `feat: add read-only demo mode`

### Task 3: Limits and safe errors

**Files:** Create `backend/app/core/usage.py`; Modify `backend/app/db/schema.py`, `backend/app/core/config.py`, `backend/app/api/chat.py`, `backend/app/api/ingest.py`, `backend/app/models/chat.py`; Test `backend/tests/test_usage.py`, `backend/tests/test_chat_errors.py`

**Interfaces:** Produces `async claim_chat_request() -> None`, raising `UsageLimitReached(message: str)`. Settings: `chat_daily_limit: int = 100`, `chat_minute_limit: int = 10`, `max_upload_mb: int = 20`

- [x] **Step 1: Tests:** `test_daily_limit_returns_429`; `test_minute_limit_returns_429`; `test_limits_apply_only_in_demo_mode`; `test_question_over_1000_characters_returns_422`; `test_history_over_6_messages_returns_422`; `test_oversized_upload_returns_413`. Update the existing chat error tests to expect the safe message, and assert that `engine down` is logged but not sent.
- [x] **Step 2: Daily count** in table `usage_daily(day DATE PRIMARY KEY, chat_requests INT)`, so it survives restarts. Use one statement: `INSERT ... ON CONFLICT (day) DO UPDATE SET chat_requests = usage_daily.chat_requests + 1 WHERE usage_daily.chat_requests < $1 RETURNING chat_requests`. No row returned means the limit is reached. Count minutes in memory.
- [x] **Step 3: Messages.** Limit: "The demo has reached its question limit. Please try again later." Other failures: "Something went wrong while answering. Please try again." Log the details on the server.
- [x] **Step 4: Uploads.** Read in 1 MB pieces and stop once over the limit.
- [x] **Step 5: Commit** `feat: add usage limits and safe error messages`

100 questions use at most 400 LLM requests, under the roughly 500 a day reported for Flash-Lite. Check the real limit in Google AI Studio before launch.

### Task 4: Demo interface

**Files:** Modify `frontend/src/App.tsx`, `IngestionZone.tsx`, `DocumentList.tsx`, `Header.tsx`, `ChatPanel.tsx`, `frontend/src/types/index.ts`

- [x] **Step 1: Read `demo_mode`** from `/health`. When on, hide upload, delete and new collection, and show "Read-only demo" with a link to the GitHub repository.
- [x] **Step 2: Waking up.** If `/health` fails, retry every 5 seconds for 2 minutes, showing "Waking the demo server. This can take about a minute." Then offer a Retry button.
- [x] **Step 3: Show the server's message** for 429 responses instead of "Chat request failed".
- [x] **Step 4: Suggested questions** that suit the demo documents.
- [x] **Step 5: Check** `pnpm lint`, `pnpm build`, and a phone-width screen in the browser. The two-pane layout must stack.
- [x] **Step 6: Commit** `feat: add demo interface`

### Task 5: Launch

**Files:** Create `render.yaml`; Modify `README.md`

Steps marked **(you)** need your accounts.

- [ ] **Step 1 (you):** Create a separate Neon project for the demo.
- [ ] **Step 2:** Run Weave locally with that database and demo mode off, and upload 2 or 3 documents you are allowed to publish to the **Default** collection, which visitors see first. The Part 3 samples are safe, and the suggested questions are about them. Delete any document that fails, because its error details would be public.
- [x] **Step 3:** Write `render.yaml` for a free Docker service: root `backend`, health check `/health`, `DEMO_MODE=true`. Mark `DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY` and `CORS_ORIGINS` as `sync: false`, so no values are committed.
- [ ] **Step 4 (you):** Create the Render service and enter those values. Use separate API keys from your local ones.
- [ ] **Step 5 (you):** Import the repository in Vercel with root `frontend` and `VITE_API_URL` set to the Render address. Then set `CORS_ORIGINS` on Render to the Vercel address.
- [ ] **Step 6: Check the live site.** A PDF and a CSV question work; sources open; a direct `DELETE` returns 403; the site recovers after 15 idle minutes; memory stays under 512 MB. The free server has only 0.1 CPU, so record the response time. If answers take over 20 seconds, consider a paid server.
- [ ] **Step 7:** Add the link and a screenshot to the README. Commit `docs: add live demo`.
