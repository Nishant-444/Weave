# Accounts Step 3: Guest Trial and Limits Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Visitors can try Weave on one file or the sample without an account, and nobody can drain the AI quota.

**Architecture:** A guest is a second kind of caller, identified by a random token whose hash is stored. Guests own collections in the same way as users, so signing up only changes the owner. All limits live in `core/usage.py` and are counted in the database with single statements.

**Tech Stack:** FastAPI, asyncpg, React, `@clerk/react`

**Spec:** `docs/superpowers/specs/2026-12-26-accounts-and-chats-design.md` ("Guest trial", "Limits")

**Needs:** steps 1 and 2 finished.

## Global Constraints

- The Global Constraints of step 1 apply, except the rule about pushing.
- Default limits, as settings where 0 turns one off: 50 questions per user per day; 3 per guest; 450 AI requests per day, of which guests use at most 200; 12 AI requests per minute; 20 guest uploads per day for all guests together; 50 documents per user.
- Guest files: 5 MB, 50 PDF pages, 5,000 CSV rows. A guest gets one upload.
- Guest data expires after 24 hours. Days follow Pacific time.
- One file is processed at a time.
- An invalid user token gives 401. It never falls back to guest access.

## Review Focus

1. Two questions sent at once by a guest with one left: only one is answered (Tasks 1 and 6).
2. Signing up while their file is still processing: it finishes, and appears in their account (Tasks 3 and 5).
3. A guest returns after 24 hours: they see a fresh trial and a short explanation, not an error (Task 5).
4. The server restarts during processing: the document is marked as failed, not "processing" forever, and a guest gets their upload back (Task 2).
5. The browser blocks local storage: the trial still works until the page is closed (Task 5).

## Changes after building step 1

- **Guests in `auth.py`:** `identify(request)` decides who is asking, and is not async. A guest token needs a database lookup, so make it async, together with `sign_in` in `tests/helpers.py`.
- **Uploads:** `CallerFirstRoute` checks the caller before the file is read. Keep it, and check that a guest has an upload left there too, before reading the file.
- **Public routes** are `OPEN_PATHS` in `tests/test_ownership.py`. Add new endpoints to `WITH_ID` or `WITHOUT_ID` in the same file.
- **`delete_collection_data` must lock the collection first** (`FOR UPDATE`), then drop its CSV tables, then its role. Otherwise a CSV being registered at that moment leaves a table behind.
- **`change_owner`** changes `job_manager.owners`.
- **`pnpm lint`** now checks the types, as `pnpm build` does.

## Changes after building step 2

- **Counting (Task 1):** `/chat` reads the saved messages before it counts the question. Keep that order. An answer that could not be saved (`saved: false`) was still given, so it is not given back.
- **Clearing the sample chat (Task 3):** `DELETE /collections/{id}/messages` changes only the caller's messages, so it must keep using `get_collection` without `write=True`.
- **Claiming during an answer (Task 3):** `/chat` saves with the owner it had when the question was sent. The save is its own task (`try_to_save`), so it also finishes after the page has moved on. If a guest is claimed before then, the answer would be saved for the old guest ID, where nobody sees it. Save it for the guest's new owner (`claimed_by`), and test this.
- **Order after claiming (Task 3):** `position` is shared by all chats, so messages added to an existing sample chat appear in the order they were asked. Changing `owner_id` is enough.
- **Clear button (Tasks 4 and 5):** `App.tsx` disables it when `canEdit` is false. Removing demo mode and hiding upload and delete in the sample must not disable it there.
- **Error codes (Task 5):** `useChat` keeps only the message of a failed request. It must also pass on `code`, for the sign-up form (`guest_questions`) and for `guest_expired`, which can also come from loading the messages.

## Built differently from this plan

**Limits**

- **AI requests are reserved when a question starts** (4, given back when it ends, or after a minute). Without this, questions sent together all passed the limits. `claim_question` returns the reservation, and `chat.py` releases it.
- **At most 3 failed questions a day are given back** to one person. SQL that the guard refuses is now answered with a fixed text and uses the question, because it has used the AI.
- **New setting `UPLOADS_PER_USER_DAY=50`.** `DOCUMENTS_PER_USER` alone did not stop someone from uploading and deleting PDFs, each of which uses an AI request.
- **At the daily AI limit, a PDF is processed without its key metrics.** The request for them also stops after 60 seconds, because other files wait for it.
- **A failed guest upload** is given back to the guest, but not to the 20 a day that guests share.

**Processing and data**

- **A failed file loses everything it had saved**: its chunks, pages, metrics and CSV table. Search and SQL do not check the status, so a second upload would have counted the data twice.
- **`IngestQueue.reserve()`** keeps a place before the document is created. Both pipelines return whether they worked.
- **Clean-up waits 10 minutes after a trial expires**, so that an answer in progress leaves nothing behind. Access ends at once.
- **Unknown and already claimed guest tokens** also give `guest_expired`, because expired guests are deleted and cannot be told apart.
- **`load_sample --replace`** keeps people's messages about the sample.
- **New files:** `core/errors.py`, `core/body_limit.py`, `db/deletion.py` (`delete_collection_data`) and `models/guest.py`.
- **Tests cannot open a database connection** (`tests/__init__.py`).

**The page**

- **The reason to sign up is in a small dialog**, whose buttons open Clerk's form. Clerk's form cannot show a reason.
- **Moving the trial waits for a sleeping server**, and offers "Try again" when it fails. Before, the account opened without the chat and without a message.
- **Asking is disabled until the first file is ready.**
- **After a trial with only the sample**, signing up opens the sample.

**Checks**

- **"Local database"** is the development database on Neon.
- **The evaluation gave 24/25, not 25/25.** For "And in the quarter after that?" the AI wrote `quarter > '2024-Q2'`, which adds up every later quarter. The code that writes the SQL did not change in this step, and the three complete runs before gave 25/25.
- **Phone width** was checked in a 390-pixel frame, not on a phone. Nishant checked signing up by hand, and a trial's file and chat moved to the account. By the server log, two cases were not reached: no question was asked in the sample before signing in, and the PDF had finished processing before the sign-in. That questions about the sample move was checked on the real database. Signing in during processing was not checked.

## Decisions made while planning

- At most 5 files wait in the queue, because waiting files are held in memory on a 512 MB server. The next upload gets "Weave is busy. Please try again in a few minutes."
- Creating guests is limited to 30 a minute for everyone together, so that a script cannot fill the table.
- Processing errors shown to people are written by Weave. Raw database and library errors are only logged.

---

### Task 1: Limits that count AI requests

**Files:** Modify `backend/app/core/usage.py`, `backend/app/core/config.py`, `backend/app/llm.py`, `backend/app/api/chat.py`, `backend/app/db/schema.py`, `backend/app/main.py`, `backend/.env.example`; Test `backend/tests/test_usage.py`

**Interfaces:** Produces
- `class LimitReached(Exception)` with `code: str` and `message: str`. `main.py` turns it into 429 with `{"detail": message, "code": code}`
- Codes: `user_questions`, `guest_questions`, `guest_upload`, `ai_quota`, `busy`, `documents`
- `counting_for(caller: Caller)`: context manager that marks AI requests as a user's or a guest's
- `async record_ai_request() -> None`: called once for every request to Gemini in `llm.py`
- `async claim_question(caller: Caller) -> None` and `async return_question(caller: Caller) -> None`
- Settings: `questions_per_user_day`, `questions_per_guest`, `ai_requests_per_day`, `guest_ai_requests_per_day`, `ai_requests_per_minute`, `guest_uploads_per_day`, `documents_per_user`

- [x] **Step 1: Tests**, replacing those for the old demo limits:
  - `test_each_ai_request_is_counted_once`: a CSV question with a repair counts 4, a PDF question 1 or 2, and a failover to Groq adds nothing
  - `test_guest_requests_count_towards_both_limits`, including requests made while the answer is streaming and during background processing
  - `test_question_is_refused_when_the_ai_limit_is_reached`: 429 with code `ai_quota`, before any AI request
  - `test_user_daily_limit` and `test_refused_question_is_not_counted`
  - `test_failed_question_is_given_back`, both before and during streaming
  - `test_closed_page_does_not_give_the_question_back`
  - `test_zero_turns_a_limit_off`, for every setting
  - `test_minute_limit_recovers_after_60_seconds`
- [x] **Step 2: Table** `usage_counts(day DATE, key TEXT, count INT, PRIMARY KEY (day, key))`. Keys: `ai`, `ai_guest`, `guest_uploads`, `questions:<owner id>`. Remove the old `usage_daily` table, which holds only demo counters.
- [x] **Step 3: Implement**, keeping the single-statement `INSERT ... ON CONFLICT ... WHERE count < limit RETURNING` that is already used. `counting_for` uses a `ContextVar`; set it inside the streaming generator as well, because that can run in another task. A question starts only when the day and minute have room, and may finish slightly over.
- [x] **Step 4: Messages:**
  - `user_questions`: "You have used today's 50 questions. More are available after midnight Pacific time."
  - `guest_questions`: "Sign up free to keep this chat and ask more."
  - `ai_quota`: "Weave has reached its AI limit for now. Please try again later."
  - `documents`: "You have reached the limit of 50 documents. Delete one to add another."
  - Numbers come from the settings.
- [x] **Step 5: Run all backend tests**, then commit `feat: limit AI requests and questions per person`

### Task 2: Safe, one-at-a-time processing

**Files:** Create `backend/app/services/ingest_queue.py`; Modify `backend/app/api/ingest.py`, `ingest_pipeline.py`, `csv_ingest_pipeline.py`, `backend/app/main.py`; Test `backend/tests/test_ingest_queue.py`

**Interfaces:** Produces
- `class IngestError(ValueError)`: its text is safe to show
- `@dataclass IngestLimits: max_pages: int | None; max_rows: int | None`, accepted by both pipelines
- `ingest_queue.submit(job: Callable[[], Awaitable[None]]) -> None`: raises `LimitReached` with code `busy` when 5 are waiting
- `async fail_interrupted_documents() -> int`, run at startup. It also drops the `csv_doc_<document id>` table of each such document, because a restart before registration leaves one that nothing else removes

- [x] **Step 1: Tests:** `test_one_file_at_a_time`; `test_sixth_waiting_file_is_refused`, with no document row left behind; `test_a_failed_job_does_not_stop_the_queue`; `test_unexpected_errors_are_hidden`: progress and `documents.error` say "This file could not be processed.", and the log has the details; `test_too_many_pages` and `test_too_many_rows`: refused before any embedding or AI request; `test_document_limit_is_checked_and_inserted_together`; `test_interrupted_documents_are_marked_failed`: the error is "The server restarted. Please upload the file again."
- [x] **Step 2: Implement.** For the document limit, take a per-owner advisory lock in the transaction that inserts the document. Messages for guests: "Without an account, a PDF can have up to 50 pages." and "Without an account, a CSV can have up to 5,000 rows."
- [x] **Step 3: Run all backend tests**, then commit `feat: process uploads one at a time`

### Task 3: Guests, the sample, and keeping the chat

**Files:** Create `backend/app/core/guests.py`, `backend/app/api/guest.py`, `backend/app/db/load_sample.py`; Modify `backend/app/core/auth.py`, `ownership.py`, `backend/app/api/collections.py`, `ingest.py`, `documents.py`, `backend/app/services/job_manager.py`, `backend/app/db/schema.py`, `backend/app/main.py`; Test `backend/tests/test_guests.py`, `test_sample.py`

**Interfaces:** Produces
- `Caller(owner_id: str, is_guest: bool = False)`; guests use `guest_<guest id>`
- `POST /guest` → 201 `{token, questions_left, uploads_left, expires_at}`; `GET /guest` → the same without the token
- `POST /guest/claim`, with both headers → `{collection_id: str | null}`
- `get_collection(collection_id, caller, write: bool = False)`, and the same for `get_document`
- `CollectionResponse` gains `is_sample: bool`
- `async delete_collection_data(conn, collection_id: UUID)`, shared by the endpoint and the clean-up
- `async delete_expired_guests() -> int`
- `job_manager.change_owner(old: str, new: str) -> None`

- [x] **Step 1: Tests, access:** `test_guest_token_is_stored_only_as_a_hash`; `test_unknown_guest_token_returns_401`; `test_expired_guest_returns_401` with code `guest_expired`; `test_bad_user_token_never_becomes_a_guest`, when both headers are sent; `test_guests_cannot_see_each_other`: 404
- [x] **Step 2: Tests, upload:** `test_guest_upload_creates_a_chat_named_after_the_file`; `test_second_guest_upload_is_refused`, also after deleting the first; `test_failed_guest_upload_is_given_back`; `test_guest_file_over_5_mb_returns_413`; `test_guest_cannot_create_a_collection`: 403 with code `sign_up`; `test_daily_guest_upload_limit`
- [x] **Step 3: Tests, sample:** `test_everyone_can_read_the_sample`; `test_nobody_can_change_the_sample`: 403 for upload and both deletes; `test_sample_chats_are_separate`; `test_own_sample_messages_can_be_cleared`
- [x] **Step 4: Tests, claiming:** `test_claim_moves_collections_messages_and_jobs`, in one transaction; `test_claim_twice_by_the_same_user_is_harmless`; `test_claim_by_another_user_returns_404`; `test_claim_of_an_expired_guest_returns_404`; `test_name_clash_adds_a_number`: "Report (2)"
- [x] **Step 5: Tests, clean-up:** `test_expired_guest_data_is_deleted`: CSV tables, role, collection, sample messages, then the guest; `test_claimed_data_is_never_deleted`; `test_one_failure_does_not_stop_the_rest`
- [x] **Step 6: Implement.** Tokens come from `secrets.token_urlsafe(32)`. Questions and uploads are claimed with one `UPDATE guests ... WHERE used < limit AND expires_at > NOW() RETURNING`. Claiming and clean-up both lock the guest row first, so that data cannot be deleted while it is being moved. Clean-up runs at startup and hourly, and also removes `usage_counts` older than 30 days. A guest upload sends no `collection_id`.
- [x] **Step 7: `python -m app.db.load_sample`** creates the collection "Sample: Northwind Cycles", owned by `sample`, from the two files in `evals/fixtures`. If it exists, the command changes nothing unless `--replace` is given.
- [x] **Step 8: Add `POST /guest` to the public routes** in the step 1 route test. `/guest/claim` must need a signed-in user.
- [x] **Step 9: Run all backend tests**, then commit `feat: add guest trial`

### Task 4: Remove demo mode

**Files:** Delete `backend/app/core/demo.py`, `backend/tests/test_demo_mode.py`; Create `backend/app/core/body_limit.py`; Modify `backend/app/main.py`, `config.py`, `models/health.py`, `api/health.py`, `.env.example`, `frontend/src/types/index.ts`, `App.tsx`, `Header.tsx`, `ChatPanel.tsx`; Test `backend/tests/test_body_limit.py`

- [x] **Step 1: Tests:** `test_large_request_returns_413`: over 1 MB for every path except upload, and over `max_upload_mb` plus 1 MB for upload; `test_request_without_a_size_returns_413`; `test_refusal_has_cors_headers`; `test_database_password_is_not_printed_with_settings`, moved from the demo tests
- [x] **Step 2: Implement** the limit as ASGI middleware, reusing the code in `demo.py`. Then remove `DEMO_MODE`, `CHAT_DAILY_LIMIT` and `CHAT_MINUTE_LIMIT`. Check: `grep -rni "demo" backend/app frontend/src` finds nothing. The sample keeps the existing suggested questions, renamed `SAMPLE_PROMPTS`.
- [x] **Step 3: Run backend and frontend checks**, then commit `refactor: replace demo mode with the guest trial`

### Task 5: The trial in the page

**Files:** Create `frontend/src/lib/guest.ts`, `frontend/src/components/GuestStart.tsx`, `frontend/src/components/SignUpPrompt.tsx`; Modify `frontend/src/AuthGate.tsx`, `App.tsx`, `lib/api.ts`, `hooks/useChat.ts`, `components/Header.tsx`, `IngestionZone.tsx`, `DocumentList.tsx`

- [x] **Step 1: First view for visitors**, in place of the signed-out page:

  ```
  Try Weave: no account needed
  Drop one PDF or CSV (up to 5 MB)
  Expires after 24 hours, then deleted. Text is sent to our AI providers.
  No file handy? Use our sample
  ```

- [x] **Step 2: Guest token.** Create it only on the first upload or sample click. Keep it in local storage, or in memory when storage is blocked. `apiFetch` sends it only when nobody is signed in.
- [x] **Step 3: Show what is left**, such as "2 questions left". New chat, a second upload, and a fourth question open Clerk's sign-up form with "Sign up free to keep this chat and ask more". The existing chat stays readable behind it.
- [x] **Step 4: After sign-up or sign-in**, claim before loading the chats, open the claimed chat, then forget the guest token. If claiming fails because of the connection, keep the token and try again on the next visit. On 404, forget it.
- [x] **Step 5: Expired trial:** on `guest_expired`, forget the token and show the first view with "Your trial has expired and its file is no longer available."
- [x] **Step 6: Documents that are processing:** while any is, reload the list every 5 seconds. Progress then survives a refresh or signing up.
- [x] **Step 7: Mark the sample** as "Sample" in the chat list, and hide upload and delete there.
- [x] **Step 8: Run** `pnpm lint` and `pnpm build`, then commit `feat: let visitors try Weave without an account`

### Task 6: Check everything on a real database

- [x] **Step 1: Load the sample** into the local database. It uses 1 AI request.
- [x] **Step 2: Parallel requests:** a short script sends 5 questions at once for a guest with 1 left. Expected: one answer and four 429s. Do the same for uploads.
- [x] **Step 3: Full visitor path at phone width:** upload, 3 questions, sign up, and find the chat and file in the account. Repeat with the sample, and with sign-up while the file is processing.
- [x] **Step 4: Expiry:** set a test guest's `expires_at` to the past and restart. Its chat, CSV table and role must be gone from the database.
- [x] **Step 5: Run the evaluation** in local mode with the limits set to 0. Expected: 25/25.
- [x] **Step 6: Update the README** and commit `docs: describe the guest trial and limits`
