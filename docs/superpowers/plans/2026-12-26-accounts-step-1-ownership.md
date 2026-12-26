# Accounts Step 1: Sign-in and Ownership Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** People sign in with Clerk, and can only see and change their own collections and documents.

**Architecture:** The backend checks Clerk's token locally and turns it into an owner ID. Every endpoint loads collections and documents through two shared ownership functions. AI-written SQL also runs as a database role that can read only one collection's CSV tables.

**Tech Stack:** FastAPI, asyncpg, PyJWT, PostgreSQL 16, React 18, `@clerk/react`

**Spec:** `docs/superpowers/specs/2026-12-26-accounts-and-chats-design.md` (build order, step 1)

**Not in this plan:** saved chats (step 2), guests, sample, new limits and removing demo mode (step 3), launch (step 4). Until step 3, a visitor who is not signed in sees only a sign-in prompt.

## Global Constraints

- No RAG frameworks and no ORM. Tests use `unittest`, with no network or database.
- Backend tests, from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Frontend checks, from `frontend/`: `pnpm lint` and `pnpm build`. Run backend and frontend checks at the same time.
- Commit directly to `main`. **Do not push or deploy before Task 5 passes:** the page does not work between Tasks 3 and 4.
- Never commit `backend/.env`, or print its values. Keep CRLF line endings in Python files.
- Someone else's ID gives 404, exactly like an ID that does not exist. A malformed ID stays 400.
- An invalid token gives 401 and never falls back to another kind of access.
- Every task: write the tests, see them fail, implement, see all tests pass, commit.

## Review Focus

1. A second person signs in on the same computer: nothing of the first person's is on screen (Task 4).
2. The page is left open for an hour, or an upload outlasts the 60-second token: the next action still works (Task 4).
3. A new user has no collections: they see "Start your first chat", not a broken or endlessly loading page (Task 4).
4. A malformed `Authorization` header, such as `Bearer` alone or `Basic abc`: 401, not 500 (Task 2).
5. A collection is deleted while its CSV is still being processed: no CSV table is left behind (Task 1).

## Built differently from this plan

- **Listing routes:** FastAPI 0.141 no longer shows included routes in `app.routes`, so the route test uses `fastapi.routing.iter_route_contexts`. A second test fails when a new endpoint is missing from the 401 and 404 checks.
- **Uploads are checked before they are read** (`CallerFirstRoute` in `auth.py`). FastAPI reads the whole body first, so an upload that took over 60 seconds was refused, and its retry too. `nginx.conf` also passes uploads on without collecting them first.
- **Deleting while a CSV is processed:** registering a CSV, deleting a document and deleting a collection all lock the collection first. A CSV table is dropped after any failure before it is registered, not only a foreign key error.
- **The database role is weaker than the spec says.** Tested on the real database: SQL that calls `set_config('role', 'none', true)` leaves the role, and can then read everything through `query_to_xml`. So the SQL check must hold on its own until step 4 closes this properly.
- **The SQL check had a hole**, found by the independent review. sqlglot writes the checked SQL again, and a name written as a string (`AS $$a, set_config(...)$$`) came back as live SQL. The guard now refuses such names and `OPERATOR(...)`, and checks the exact text that will run a second time.
- **Smaller review findings, also fixed:** missing access to older CSVs is repaired at every start; deleting also removes the table of a CSV whose loading was interrupted; a warning appears when `LOCAL_USER_ID` replaces Clerk; the upload progress card goes away when the connection is lost; `pnpm lint` now checks the code.
- **PostgreSQL 16 or later is required**, because `GRANT ... WITH SET` is always used.
- **`azp`:** a token that names a site is refused when `CLERK_AUTHORIZED_PARTIES` is empty.
- **The page** also shows a message when Clerk does not load, and the "did not respond" notice when the chat list cannot be loaded. `DocumentList.tsx` changed too, for the word "chat".
- **`pnpm lint` checks no files:** the root `tsconfig.json` lists none. `pnpm build` does the type check.

## Files

| File | Responsibility |
|---|---|
| `backend/app/db/sql_roles.py` (new) | Create, grant and drop the role of each collection |
| `backend/app/core/auth.py` (new) | Turn a request into a caller, or 401 |
| `backend/app/core/ownership.py` (new) | Load a collection or document only for its owner |
| `backend/app/db/assign_owner.py` (new) | Command that gives existing collections to a user |
| `frontend/src/lib/sse.ts` (new) | Read server-sent events from a `fetch` response |
| `frontend/src/lib/api.ts` | `apiFetch`, which adds the token |
| `frontend/src/AuthGate.tsx` (new) | Clerk, signed-out page, and the app for the current user |

---

### Task 1: A database role per collection

**Files:** Create `backend/app/db/sql_roles.py`; Modify `backend/app/core/database.py`, `backend/app/db/schema.py`, `backend/app/services/csv_ingest_pipeline.py`, `backend/app/services/insights.py`, `backend/app/services/sql_engine.py`, `backend/app/api/collections.py`; Test `backend/tests/test_sql_roles.py`, and update `test_sql_engine.py`, `test_insights.py`, `test_collections_api.py`

**Interfaces:** Produces
- `role_name(collection_id: UUID) -> str`: `weave_c_` plus the 32 hex digits
- `async grant_table(conn, collection_id: UUID, table_name: str) -> None`
- `async drop_role(conn, collection_id: UUID) -> None`
- `async ensure_roles() -> None`
- `db.fetch_all_readonly(query: str, role: str, timeout_ms: int = 10_000)`; `role` is required, so no caller can forget it

- [x] **Step 1: Try it on the real database.** Write a throwaway script outside the repository. In one transaction that is always rolled back: create a `NOLOGIN` role and two tables, grant `SELECT` on the first table to the role, grant the role to `CURRENT_USER` (`WITH SET TRUE, INHERIT FALSE` on PostgreSQL 16 and later), then `SET LOCAL ROLE`. Expected: the first table can be read; the second, and `documents`, fail with "permission denied". Use savepoints around the expected failures. **If creating or switching roles is refused, stop and ask Nishant**, as the spec says.
- [x] **Step 2: Tests**, with a fake connection that records statements:
  - `test_role_name_is_fixed_by_the_collection`: `UUID(int=1)` gives `weave_c_00000000000000000000000000000001`
  - `test_readonly_query_switches_role_first`: the order is timeout, `SET LOCAL ROLE "weave_c_..."`, query, all inside a read-only transaction
  - `test_ai_sql_runs_as_the_collection_role` in `test_sql_engine.py`, for both the first query and the repaired one
  - `test_csv_is_registered_and_granted_in_one_transaction`
  - `test_failed_registration_drops_the_csv_table`: when registering raises a foreign key error, `DROP TABLE IF EXISTS "csv_doc_..."` runs (Review Focus 5)
  - `test_deleting_a_collection_drops_its_role`: after its CSV tables are dropped, in the same transaction
- [x] **Step 3: Implement `sql_roles.py`.** Creating a role that exists must not fail, including when two uploads run at once: use a `DO` block that ignores `duplicate_object`. `drop_role` uses `DROP ROLE IF EXISTS`; dropping the tables first removes the grants.
- [x] **Step 4: Use it.** Move the `csv_tables` insert and `grant_table` into one `db.transaction()`. `ensure_roles()` runs at the end of `init_schema()` and covers CSV tables from before this change, skipping collections whose role already exists. If it fails, log an error: CSV questions then fail safely, and the rest of the app works.
- [x] **Step 5: Run all backend tests.** Expected: `OK`.
- [x] **Step 6: Commit** `feat: isolate AI-written SQL with database roles`

### Task 2: Check who is asking

**Files:** Create `backend/app/core/auth.py`; Modify `backend/app/core/config.py`, `backend/app/main.py`, `backend/pyproject.toml`, `backend/uv.lock`, `backend/.env.example`; Test `backend/tests/test_auth.py`

**Interfaces:** Produces
- `@dataclass(frozen=True) class Caller: owner_id: str`
- `verify_clerk_token(token: str) -> str`: returns the Clerk user ID, or raises `InvalidToken`
- `async current_caller(request: Request) -> Caller`: FastAPI dependency; raises 401 with detail `"Please sign in."`
- Settings: `clerk_jwt_key: Optional[str]`, `clerk_issuer: Optional[str]`, `clerk_authorized_parties: List[str] = []` (same formats as `cors_origins`), `local_user_id: Optional[str]`

- [x] **Step 1: Add the library:** `uv add "pyjwt[crypto]"`, from `backend/`.
- [x] **Step 2: Tests**, with an RSA key pair made in the test, and settings patched so that the local `.env` has no effect:
  - `test_valid_token_returns_the_user_id`: `sub` `user_a` gives `Caller("user_a")`
  - `test_bad_tokens_return_401`, one subtest each: expired; `nbf` in the future; signed by another key; wrong `iss`; `azp` not in the list; no `sub`; algorithm `none`; `HS256` signed with the public key text
  - `test_missing_azp_is_accepted`, as Clerk's docs allow
  - `test_malformed_headers_return_401`: none, empty, `Bearer`, `Bearer `, `Basic abc`, `Bearer not-a-token` (Review Focus 4)
  - `test_without_clerk_settings_every_token_is_refused`
  - `test_local_user_needs_no_token`: with `local_user_id="user_local"`
  - `test_local_user_is_refused_outside_development`: `Settings(app_env="production", local_user_id="user_local", ...)` raises `ValidationError`
  - `test_key_with_escaped_newlines_works`: a key holding the two characters `\n`, as `.env` files and Render often store it
- [x] **Step 3: Implement.** Accept `RS256` only; require `exp`, `nbf`, `iss` and `sub`; allow 5 seconds of clock difference. Log why a token was refused, but never the token. At startup, warn if neither Clerk nor `LOCAL_USER_ID` is set.
- [x] **Step 4: Describe the new settings** in `.env.example`, with `LOCAL_USER_ID` commented out.
- [x] **Step 5: Run all backend tests.** Expected: `OK`.
- [x] **Step 6: Commit** `feat: verify Clerk sign-in tokens`

### Task 3: Ownership on every endpoint

**Files:** Create `backend/app/core/ownership.py`, `backend/app/db/assign_owner.py`; Modify `backend/app/db/schema.py`, all of `backend/app/api/` except `health.py`, `backend/app/models/chat.py`, `backend/app/services/job_manager.py`, `query_router.py`, `semantic_engine.py`, `sql_engine.py`; Test `backend/tests/test_ownership.py`, `test_assign_owner.py`, and update the existing API tests

**Interfaces:**
- Consumes: `Caller`, `current_caller` (Task 2); `drop_role` (Task 1)
- Produces:
  - `async get_collection(collection_id: str, caller: Caller) -> dict`: 400 malformed, 404 not theirs
  - `async get_document(document_id: str, caller: Caller) -> dict`: the same, checked through its collection
  - `job_manager.create_job(document_id: str, owner_id: str) -> str` and `job_manager.is_owner(job_id: str, owner_id: str) -> bool`
  - `route_query`, `stream_semantic_rag` and `stream_sql_aggregation` take `collection_id: UUID`
  - `async assign_owner(user_id: str) -> int`: the number of collections changed

- [x] **Step 1: Tests:**
  - `test_every_route_needs_a_caller`: walk `app.routes` and fail for any API route without `current_caller` among its dependencies, except `/`, `/health` and `/api/health`. New endpoints are then covered automatically
  - `test_no_token_returns_401`, for every endpoint, with and without `/api`
  - `test_someone_elses_id_returns_404`, for: get and delete collection, documents, insights, upload, chat, document text, CSV schema, CSV preview, delete document, and upload progress. Also assert that nothing was changed and no AI request was made
  - `test_queries_filter_by_owner`: the caller's ID is a parameter of both ownership queries and of the collection list query
  - `test_documents_needs_a_collection`, `test_upload_needs_a_collection` and `test_chat_needs_a_collection`: 422 without `collection_id`
  - `test_same_name_for_two_owners_is_allowed`, and `test_duplicate_name_for_one_owner_returns_400`: a `UniqueViolationError` from the insert becomes 400
  - `test_assign_owner_only_changes_unowned_collections`, and `test_name_clash_changes_nothing`: exits with a message naming the clash
  - Replace `test_default_collection_returns_400` with `test_any_owned_collection_can_be_deleted`
- [x] **Step 2: Schema**, safe to run again on an existing database: add `owner_id TEXT` to `collections`; drop the constraint `collections_name_key`; add a unique index on `(owner_id, LOWER(name))`. Stop creating the Default collection.
- [x] **Step 3: Implement the ownership functions** and use them in every endpoint, before any other work. In `/chat`, check ownership before counting the question.
- [x] **Step 4: Remove** looking up collections by name, and every fallback to "Default", from `api/` and `services/`. Check: `grep -rniE "'Default'|\"Default\"|LOWER\(name\) = " backend/app` finds nothing.
- [x] **Step 5: Add the command** `python -m app.db.assign_owner <user id>`. It refuses an ID that does not start with `user_`, and prints how many collections changed.
- [x] **Step 6: Run all backend tests.** Expected: `OK`.
- [x] **Step 7: Commit** `feat: give every collection an owner`

`/chat` keeps using the `history` sent by the page for now. Step 2 of the design replaces it with saved messages.

### Task 4: Sign-in in the page

**Files:** Create `frontend/src/lib/sse.ts`, `frontend/src/AuthGate.tsx`, `frontend/.env.example`; Modify `frontend/src/lib/api.ts`, `main.tsx`, `App.tsx`, `components/Header.tsx`, `components/DocumentInspectorModal.tsx`, `components/NewCollectionModal.tsx`, `components/ChatPanel.tsx`, `frontend/package.json`, `frontend/pnpm-lock.yaml`

**Interfaces:** Produces
- `setTokenGetter(getter: ((fresh: boolean) => Promise<string | null>) | null): void`
- `apiFetch(endpoint: string, init?: RequestInit): Promise<Response>`
- `readEvents(response: Response): AsyncGenerator<{ event: string; data: string }>`

- [x] **Step 1: Read Clerk's current React quickstart**, then `pnpm add @clerk/react`. Confirm that it supports React 18; if it does not, stop and ask before upgrading React. Clerk's current version uses `<Show>` in place of the older `<SignedIn>` and `<SignedOut>`.
- [x] **Step 2: `apiFetch`** asks for a token before every request. On a 401 it retries once with a fresh token (`getToken({ skipCache: true })`). Use it for every call except `/health`. Check: `grep -rnE "[^a-zA-Z]fetch\(|EventSource" frontend/src` finds only `api.ts` and `health.ts`.
- [x] **Step 3: `readEvents`:** move the existing stream reading out of `handleSendMessage`, and use it for chat and upload progress. If progress stops early, reload the documents, as now.
- [x] **Step 4: `AuthGate`:**
  - Signed out: the Weave name, "Ask questions about your PDFs and CSVs, with sources you can check.", and "Sign in" and "Sign up" buttons that open Clerk's forms over the page.
  - Signed in: `<App key={userId} />`, so that a different user starts from a clean page. Stop running requests when `App` closes.
  - Without `VITE_CLERK_PUBLISHABLE_KEY`: show the app without Clerk, for use with the backend's `LOCAL_USER_ID`. In a production build, show "Sign-in is not configured." instead.
- [x] **Step 5: Header and wording:** add Clerk's account menu. The menu says "Chats" and the button "New chat"; code keeps the word "collection". With no collections, show "Start your first chat" with a button, and hide upload and the question box.
- [x] **Step 6: Run** `pnpm lint` and `pnpm build`. Expected: no errors.
- [x] **Step 7: Check in the browser** with `LOCAL_USER_ID` set: the empty state, new chat, a CSV upload with live progress, a question, opening a source, and deleting. Repeat the main path at phone width.
- [x] **Step 8: Commit** `feat: add sign-in to the page`

### Task 5: Set up Clerk and check everything together

**Files:** Modify `README.md`, `backend/evals/README.md`, `docker-compose.yml`, `frontend/Dockerfile`, `docs/superpowers/specs/2026-12-23-weave-roadmap-design.md`

Steps marked **(you)** need your accounts.

- [x] **Step 1 (you): Create a Clerk application** in development mode. Turn on email and password, require the emailed code at sign-up, and turn social sign-in off. Put `CLERK_JWT_KEY` (the PEM public key), `CLERK_ISSUER` (the Frontend API URL) and `CLERK_AUTHORIZED_PARTIES=http://localhost:5173` in `backend/.env`, and `VITE_CLERK_PUBLISHABLE_KEY` in `frontend/.env.local`. Clerk's secret key is not needed.
- [x] **Step 2 (you): Sign up, sign out, then reset the password** with an emailed code. If Clerk's ready-made form has no reset, stop and choose between a small custom form and leaving it out.
- [x] **Step 3: Give your existing collections to your account** with `assign_owner`, using the user ID from Clerk's dashboard. Your documents and answers must appear as before.
- [x] **Step 4: Check with two accounts.** A second account sees none of the first one's chats. Using the second account's token, request the first one's collection, document, insights and progress IDs directly: every one gives 404.
- [x] **Step 5: Check the review points by hand:** sign out and in as the other user in the same tab; leave the page open for 5 minutes, then ask a question; upload a PDF that takes over a minute. (The upload was tested as a CSV that took 31 seconds with a 12-second token, sent straight to the backend, not as a PDF of over a minute from the page.)
- [x] **Step 6: Run the evaluation** with `LOCAL_USER_ID=user_eval` set only for that server process: `python -m evals.run`. Expected: 25/25, as before. It uses roughly 60-80 of the day's 500 Gemini requests. It pauses 5 seconds between questions; if it meets the limit of 15 requests a minute, use `--delay 12`.
- [x] **Step 7: Documentation.** README: Clerk setup, local mode, ownership, PostgreSQL 16, and a corrected Groq model list (`llama-3.3-70b-versatile` is not available to this account). Pass the Clerk settings through `docker-compose.yml`, with the page's key as a build argument in `frontend/Dockerfile`. Add the four steps of this project to the roadmap, and mark the read-only demo as replaced.
- [x] **Step 8: Run all backend and frontend checks**, then commit `docs: describe accounts and Clerk setup`
