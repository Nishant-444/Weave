# Accounts Step 4: Launch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Weave is public on its own domain, with accounts and the guest trial, and is safe for strangers' files.

**Architecture:** Vercel serves the page on the domain, Render runs the backend, a separate Neon database holds production data, and Clerk runs in production mode. Clerk tells Weave when an account is deleted.

**Tech Stack:** Vercel, Render, Neon, Clerk, Gemini, Groq

**Spec:** `docs/superpowers/specs/2026-12-26-accounts-and-chats-design.md` ("Before launch").

**Needs:** steps 1 to 3, which are finished. Their plans are in the Git history. Steps marked **(you)** need your accounts, money or a decision.

## Order of work

Nishant decided on 2026-12-26 to leave deployment out for now. The code is done first: the known problems below, then Tasks 1, 1b and 2. All of that is done. Later: "Decisions needed first", Task 3 with the privacy page and `render.yaml`, and Task 4.

## Built differently from this plan

- **Task 1:** claimed `guests` rows are deleted too, first, in the same order as claiming a trial. Only IDs that start with `user_` are accepted, so a message can never delete the sample. The setting is `CLERK_WEBHOOK_SECRET`, and without it every message is refused. The signature is also tested with an example made by Svix. Not checked with a real message from Clerk, which needs a public address.
- **Task 1b:** one shared login for all collections, so `sql_guard` is still what keeps collections apart. Weave creates the login from `SQL_DATABASE_URL`, refuses one with other rights, and needs it unless `APP_ENV=development`. The full attack was run on a local PostgreSQL 16, with `ts_stat` instead of `query_to_xml`: it read `documents` before the change and was refused after it. On the real development database, connected as that login, the CSV tables were readable and the same attack on `documents`, `messages`, `guests` and `chunks` was refused.
- **Task 2:** this is in `apiFetch`, for every request. The text is "Weave was asleep or could not be reached. Please send that again.", because the page cannot tell the two apart.
- **Two servers at once:** a new server still marks the old one's unfinished file as failed. The old one can no longer complete it, so the person sees that they must upload it again.

## Changes after building step 3

- **`delete_collection_data`** is in `app/db/deletion.py` and needs a transaction.
- **Data of a deleted account (Task 1)** is also in these places: `messages` with their `owner_id` (their questions about the sample), `usage_counts` with the keys `questions:<id>`, `returned:<id>` and `uploads:<id>`, and `guests.claimed_by`.
- **`OPEN_PATHS`** in `tests/test_ownership.py` now holds `(method, path)` pairs.
- **The size limit** in `core/body_limit.py` also applies to the webhook: 1 MB.
- **`apiFetch`** now handles an expired trial for every request. Failed requests become an `ApiError` with the server's `code`, through `errorFrom`. Moving a trial already waits for a sleeping server (Task 2).
- **`render.yaml`** still has the demo settings, which the backend no longer knows. The new limits to add are listed in the README under "Guest trial and limits".
- **Two servers at once (Task 3):** run `load_sample` while no server is starting, or its files are marked as failed.

### Known problems to fix before launch

Found by the review of step 3, and fixed after it:

- [x] A repeated claim, after the first one's reply was lost, opens the sample instead of the moved chat. The chat is still in the list.
- [x] A trial that expires while someone signs up is not explained.
- [x] "Your trial has expired" shows again after a new trial with the sample and then New chat.
- [x] When the database cannot be reached at startup, unfinished files stay "processing" until the next restart.
- [x] An empty AI answer uses up a question.
- [x] Two servers at once: the old one could complete a file whose data was gone.

## Global Constraints

- No RAG frameworks and no ORM. Tests use `unittest`, with no network or database.
- Backend tests, from `backend/`: `.venv\Scripts\python.exe -m unittest discover -s tests -t .`
- Frontend checks, from `frontend/`: `pnpm lint` and `pnpm build`.
- Commit directly to `main`. Never commit `backend/.env`, or print its values. Keep CRLF line endings in Python files.
- Someone else's ID gives 404, exactly like an ID that does not exist. An invalid token gives 401.
- Every task: write the tests, see them fail, implement, see all tests pass, commit.
- Production never shares a database, Google project, API key or Clerk instance with development.
- Secrets are entered in each service's dashboard, never committed.
- The free Render server has 512 MB and 0.1 CPU, and sleeps after 15 idle minutes.

## Review Focus

1. The server falls asleep while the page is open: the next action shows the waking notice, not an error (Task 2).
2. A forged account-deletion message deletes nothing (Task 1).
3. Clerk sends the same deletion twice, or for someone with no data: success both times (Task 1).
4. A large scanned PDF on the small server: it finishes or fails with a message, and the server does not crash (Task 4).
5. The site is opened at `www.` or the `vercel.app` address: it redirects to the main address, where sign-in works (Task 3).

---

### Decisions needed first (you)

- [ ] **A domain.** Clerk production needs one, with access to its DNS records.
- [ ] **Paid or free Gemini.** Google's terms say that on the free tier it uses submitted content to improve its products, that human reviewers may read it, and that confidential or personal information should not be submitted. On the paid tier it does not use prompts or answers this way. **Recommended: paid**, with a spending cap, because strangers will upload real files. If you stay on free, the upload notice must say this plainly. Also read the terms for apps offered to people in Europe, the UK and Switzerland, and Groq's data terms, before deciding.

### Task 1: Delete a person's data with their account

**Files:** Create `backend/app/api/webhooks.py`, `backend/app/core/webhooks.py`; Modify `backend/app/core/config.py`, `backend/app/api/__init__.py`, `backend/.env.example`; Test `backend/tests/test_webhooks.py`

**Interfaces:**
- Consumes: `delete_collection_data` (step 3)
- Produces: `POST /webhooks/clerk`; `verify_webhook(headers: Mapping[str, str], body: bytes, now: float) -> dict`, raising `InvalidWebhook`; `async delete_user_data(user_id: str) -> int`; setting `clerk_webhook_secret: Optional[SecretStr]`

- [x] **Step 1: Tests:** valid signature; wrong signature; changed body; timestamp over 5 minutes old; several signatures in one header, where one is valid; missing headers; no secret configured. Every invalid case returns 400 and deletes nothing. `user.deleted` removes the user's collections, CSV tables, roles, sample messages and usage counts. Repeating it returns 200. Other events return 200 and do nothing. A database failure returns 500, so that Clerk tries again.
- [x] **Step 2: Implement** with the standard library: HMAC-SHA256 over `{svix-id}.{svix-timestamp}.{raw body}`, using the base64 part of the `whsec_` secret, and `hmac.compare_digest`. Check this against Svix's current guide for manual verification. Add the path to `OPEN_PATHS` in `tests/test_ownership.py`.
- [x] **Step 3: Run all backend tests**, then commit `feat: delete a person's data with their account`

### Task 1b: Make the AI SQL role impossible to leave

Found while building step 1: `SET LOCAL ROLE` can be undone from inside a query with `set_config`, so only the SQL check prevents it. The independent review of step 1 then found a way past that check (now fixed), so do this task before anyone else can use Weave.

- [x] **Step 1: Run AI-written SQL on a separate connection**, logged in as its own database user (`SQL_DATABASE_URL`). That user owns nothing and has no rights except to switch to the collection roles, so leaving a role gives it nothing. It can still switch to another collection's role, so first decide with Nishant whether that is enough, or whether each collection needs its own login.
- [x] **Step 2: Check on the real database**, rolled back: after `set_config('role', 'none', true)`, reading `documents` through `query_to_xml` fails.

### Task 2: Survive a sleeping server

**Files:** Modify `frontend/src/lib/api.ts`, `frontend/src/App.tsx`, `frontend/src/hooks/useChat.ts`

- [x] **Step 1: When a request gets no response**, show the existing waking notice and wait for `/health`. Then repeat reads automatically. Do not repeat questions, uploads or deletions: keep the typed question in the box, and say "Weave was asleep. Please send that again." `ChatPanel` empties the box when a question is sent, so `send` must report this failure to it. Loading a chat already has `reload` in `useChat`.
- [x] **Step 2: Check in the browser** by stopping the local backend with the page open, asking a question, then starting it again.
- [x] **Step 3: Run** `pnpm lint` and `pnpm build`, then commit `fix: recover when the server was asleep`

### Task 3: Set up the services

**Files:** Modify `render.yaml`, `frontend/vercel.json`, `README.md`; Create `frontend/public/privacy.html`

- [ ] **Step 1: `render.yaml`:** remove the demo settings, rename the service `weave-api`, and add the new limits. Mark the Clerk settings, both database addresses (`DATABASE_URL` and `SQL_DATABASE_URL`), API keys and `CORS_ORIGINS` as `sync: false`.
- [ ] **Step 2: Privacy page**, linked from the upload notice and the footer: what is stored (including chats, whose sources keep a short piece of a document's text after the document is deleted, until the chat is cleared), for how long, who receives the text (Google or Groq, Clerk, Neon, Render, Vercel), how to delete an account, and a contact address that you choose. It must match the Gemini decision above. It is a plain description, not legal advice.
- [ ] **Step 3 (you): Neon:** a new project for production, in the region nearest to Render's. It must run PostgreSQL 16 or later. The database user needs `CREATEROLE`. Check the roles there, in a transaction that is rolled back: a role that may read one table can read it after `SET LOCAL ROLE`, but gets "permission denied" for a second table and for `documents`.
- [ ] **Step 4 (you): Google and Groq:** a new Google project and new keys for Weave only, because limits are shared by everything in a project. Check its limits in AI Studio, and adjust `AI_REQUESTS_PER_DAY` and `AI_REQUESTS_PER_MINUTE` to about 90% and 80% of them.
- [ ] **Step 5 (you): Clerk production:** create the production instance, add its DNS records, and repeat the sign-in settings from development: email and password on, the emailed code required at sign-up, social sign-in off. Check that a password can be reset. Add a webhook for `user.deleted` to `<Render address>/webhooks/clerk`.
- [ ] **Step 6 (you): Render and Vercel:** create the service from `render.yaml`, import `frontend` into Vercel, add the domain, and choose one main address that the others redirect to. Set `CORS_ORIGINS` and `CLERK_AUTHORIZED_PARTIES` to exactly that address.
- [ ] **Step 7: Load the sample** into the production database from your computer, with `load_sample`.
- [ ] **Step 8: Commit** `feat: prepare production deployment`

### Task 4: Check the live site

- [ ] **Step 1: The full path** on a phone and a computer: guest upload, 3 questions, sign up with the emailed code, chat kept, password reset, sign out. Also sign in after asking a question in the sample, and while a large PDF is still processing.
- [ ] **Step 2: Privacy between people:** with two accounts on the live address, the second sees none of the first one's chats. With the second account's token, request the first one's collection, document, insights and progress IDs directly: every one gives 404.
- [ ] **Step 3: Speed and memory:** a 5 MB PDF, a 50-page scanned PDF, and a 5,000-row CSV. Record the times and peak memory. Memory must stay under 512 MB. If processing takes over 3 minutes, or answers over 20 seconds, lower the guest limits or choose a paid server.
- [ ] **Step 4: Sleep:** leave the page open for 20 minutes, then ask a question.
- [ ] **Step 5: Delete a test account** in Clerk. Its data must be gone from the database.
- [ ] **Step 6: Alerts (you):** turn on email alerts for failed deployments in Render, and a spending alert if Gemini is paid.
- [ ] **Step 7: Finish:** add the link and a screenshot to the README, update the roadmap, and remove the finished plans, as you did for earlier parts. Commit `docs: announce the live site`
