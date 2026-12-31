# Weave: Accounts, Saved Chats and Guest Trial

**Date:** 2026-12-26
**Status:** Approved by Nishant on 2026-12-26. Steps 1 to 3 are built; the launch is on hold. Updated 2026-12-31.
**Replaces:** the read-only demo in Part 5 of the roadmap (`2026-12-23-weave-roadmap-design.md`)

Items marked **(call)** were not discussed. They are proposals, open to change.

## Intent

People can sign up, and each person has several private chats, each with its own documents. Someone without an account can try Weave on one file of their own before deciding to join.

**Assumption:** visitors are a mix of employers viewing a portfolio project and early real users.

## Goals

- Nobody can read, change or detect another person's data, including through a direct API call or AI-written SQL.
- Chats are still there after a refresh or on another device.
- A visitor can get an answer without an account, even with no file to hand.
- Signing up keeps the visitor's file and chat.
- The shared AI quota cannot be drained by one person.

## Non-goals

- Sharing collections, teams, roles, or several chats over one set of documents.
- Social sign-in, a second factor at every sign-in (paid in Clerk production), payments.
- Resend. Clerk sends the codes.
- An admin page.

## What would make this a failure

- One endpoint that skips the ownership check.
- A visitor who meets a sign-in wall or an empty page first.

## Constraints

- No RAG frameworks and no ORM. Work goes directly on `main`.
- Render free server: 512 MB, 0.1 CPU, sleeps after 15 idle minutes.
- Gemini and Groq free tiers. A question uses up to 4 LLM requests, and a PDF upload uses 1.
- Clerk production needs a domain Nishant owns; `vercel.app` does not work. Development mode allows 100 users and is not secure enough for production.

## Approaches considered

### Sign-in

1. **Clerk (chosen by Nishant).** Ready-made screens, emailed codes and password reset. Sign-in then depends on an outside service, and production needs a domain.
2. **Custom, with Argon2id and Resend.** Full control, but more to build and keep secure. Resend needs a domain too.

### People without an account

1. **One file or a sample, 3 questions (chosen by Nishant).** They see Weave work on their own data. Needs limits and automatic deletion.
2. **Read-only samples.** Already built and safest, but less convincing.
3. **Sign-in required.** Simplest, but many visitors would leave.
4. **Full guest access.** Most work, and easiest to abuse.

### Isolating AI-written SQL **(call)**

1. **Current SQL check plus a database role per collection (proposed).** The role can read only that collection's CSV tables, so a mistake in the check exposes nothing. The roadmap already says real accounts need this.
2. **Current SQL check only.** Less work, but a single layer between users.

## Design

### Who is asking

Every request is made by one of:

| Caller | Sends | Owner ID |
|---|---|---|
| User | `Authorization: Bearer <Clerk session token>` | Clerk user ID, `user_...` |
| Guest | `X-Guest-Token: <random token>` | `guest_<guest id>` |
| Nobody | neither | none: only `/`, `/health` and `POST /guest` work |

- The backend checks Clerk's token locally with Clerk's public key, using `PyJWT` **(call)**: RS256 signature, `exp`, `nbf`, `iss`, and `azp` against a list of allowed sites. An invalid token gets 401, and never falls back to guest access.
- Tokens last about 60 seconds, so the frontend asks Clerk for one before every request.
- `POST /guest` creates a guest and returns its token once. Only the SHA-256 hash is stored. The browser keeps the token in local storage. The page calls this only when a visitor uploads a file or opens the sample.
- No `users` table. Clerk holds emails and passwords; Weave stores only the user ID.

**Local mode (call):** setting `LOCAL_USER_ID` makes every request act as that user, so that tests and `evals/run.py` work without Clerk. The server refuses to start if it is set and `APP_ENV` is not `development`. Only in this mode, `/chat` uses the `history` sent in the request, because the evaluation cases need it.

### Ownership

- `collections` gains `owner_id TEXT`. Documents, chunks, insights and CSV tables get their owner through their collection.
- Two shared functions, one for collections and one for documents, load a row only if the caller may use it. Every endpoint goes through them. Someone else's ID gives 404, the same as an ID that does not exist.
- Upload progress jobs record their owner, and are checked too.
- `/documents` requires `collection_id`.
- Names are unique per owner, ignoring capitals. The app-wide unique constraint is dropped.
- Looking up collections by name, and falling back to "Default", are removed from the chat, upload, routing, search and SQL code. An unknown collection is a 404.
- The Default collection is no longer created. Someone with no chats sees "Start your first chat" **(call)**.

**Existing data (call):** existing collections have no owner, so nobody can see them. A command, `python -m app.db.assign_owner <user id>`, gives them all to one user.

### AI-written SQL

- Each collection with a CSV gets a PostgreSQL role without login, which may only `SELECT` from that collection's CSV tables. Uploading a CSV adds the permission, and deleting the collection drops the role.
- `fetch_all_readonly` switches to that role inside its existing read-only transaction.
- **Added on 2026-12-31:** this runs on a separate connection with its own login (`SQL_DATABASE_URL`), because SQL can leave a role with `set_config`. The login can only switch to these roles, so leaving one does not give access to documents, chats or accounts.
- The existing SQL check stays as the first layer.
- **Try this on Neon first.** If Neon does not allow it, stop and bring the choice back to Nishant.

### Saved chats

New table `messages`: `id`, `collection_id` (deleted with its collection), `owner_id`, `role`, `content`, `route`, `route_reason`, `searched_for`, `citations JSONB`, `created_at`.

- One collection is one chat. `owner_id` is here as well because everyone shares the sample collection, but each person has their own chat in it.
- `GET /collections/{id}/messages` returns the caller's chat, oldest first.
- `DELETE /collections/{id}/messages` clears it. The existing clear button uses this, after a confirmation.
- The server reads the last 6 messages itself for follow-up questions.
- Question and answer are saved together once the answer is complete. Failed answers, and answers cut off by closing the page, are not saved **(call)**.
- Citations keep their snippet, so old answers still make sense after a document is deleted. Opening the full document then says that it was deleted.

### Guest trial

```
Try Weave: no account needed
┌───────────────────────────────────────┐
│  Drop one PDF or CSV (up to 5 MB)     │
│  Expires after 24 hours, then deleted │
│  Text is sent to our AI providers     │
└───────────────────────────────────────┘
   No file handy? Use our sample

After 3 answers: "Sign up free to keep this chat and ask more"
```

- Table `guests`: `id`, `token_hash`, `questions_used`, `uploads_used`, `created_at`, `expires_at`, `claimed_by`.
- A guest gets one upload and 3 questions in total, across their file and the sample. Both are counted in a single SQL statement, so that parallel requests cannot exceed them.
- A question that fails because of Weave or the AI provider is given back. A failed upload is given back too **(call)**.
- Guest files are limited to 5 MB, 50 PDF pages or 5,000 CSV rows **(call)**, because processing is slow on 0.1 CPU.
- Guests can delete their file, but this does not give them another upload.
- New chat, a second upload and a fourth question open the sign-up window. The page keeps showing the existing chat.
- After 24 hours the token stops working. The data is deleted at server start and then hourly. A sleeping server deletes it when it next wakes, which is why the text says "expires, then deleted".

**Sample:** one collection owned by `sample`, holding the Northwind PDF and CSV from `backend/evals/fixtures`. Everyone can read it and nobody can change it. Signed-in users see it in their list, marked "Sample". A command, `python -m app.db.load_sample`, creates it, and is run from a developer's computer against the chosen database.

**Keeping the chat after sign-up:** the page calls `POST /guest/claim` with both tokens. In one transaction, the guest's collection and messages move to the user and the guest is marked as claimed. Repeating the call by the same user is harmless; another user gets 404. A name clash adds a number, such as "Report (2)". An upload still being processed continues, because the collection ID does not change. If the user already has messages in the sample chat, the guest's are added to them.

### Limits

All are settings, and 0 turns a limit off. Starting values **(call)**:

| Limit | Value |
|---|---|
| Questions per user per day | 50 |
| Questions per guest | 3 |
| AI requests per day, everyone together | 450, of which guests can use at most 200 |
| AI requests per minute, everyone together | 12 |
| Guest uploads per day, all guests together | 20 |
| Documents per user | 50, up to 20 MB each |
| Files processed at once | 1; others wait in the queue |

- The shared limits count real AI requests (2-4 per question, 1 per PDF upload), because that is what the providers count. A question starts only if there is room, and may finish slightly over the limit.
- **Checked 2026-12-26:** Google AI Studio shows 15 requests a minute, 250,000 tokens a minute and 500 requests a day for free Gemini 3.5 Flash-Lite. These belong to the Google project, so any other app using the same project shares them. Groq reports 100 requests a day and 8,000 tokens a minute, so it is only a small backup.
- Days follow Pacific time, as now. `core/usage.py` is extended, not replaced.
- Messages say which limit was reached and when to return. Only the guest limit suggests signing up.
- `DEMO_MODE` and its middleware are removed. The 1 MB body limit is kept for every request except uploads.

### Interface

- **Header:** "Sign in" and "Sign up" for visitors; Clerk's account menu for users. Both forms open over the page.
- **Chat list:** the collection menu now says "Chats" and "New chat". Code and API keep the word "collection" **(call)**.
- **Requests:** one shared function adds the right token to every call. Upload progress moves from `EventSource`, which cannot send headers, to the stream reading that chat already uses.
- **Signing out** clears everything on screen, so the next person at the same computer sees nothing.
- **A sleeping server** still shows the existing waking notice.

### Clerk setup

- Email and password only, with a required emailed code at sign-up and for password reset. Prefer Clerk's ready-made forms. Confirm early that they include password reset; Clerk's docs confirm the feature, but mainly describe it for custom forms.
- New settings: `CLERK_JWT_KEY`, `CLERK_ISSUER`, `CLERK_AUTHORIZED_PARTIES`, `VITE_CLERK_PUBLISHABLE_KEY`. Weave does not need Clerk's secret key.

## Build order

Each step works and is tested before the next one starts.

1. **Accounts and ownership:** Clerk, ownership checks, SQL roles, existing data.
2. **Saved chats.**
3. **Guest trial and limits:** sample, claiming, deletion, removal of demo mode.
4. **Launch:** needs the domain. Rewrite the rest of the Part 5 plan, `render.yaml` and the README to match.

Until step 3 is finished, nothing should be public.

## Testing

Backend tests use `unittest` with no network or database, as now, so tokens are signed with a test key.

- Every route is listed from the app itself and checked for a caller, so a new unprotected endpoint fails the tests.
- For each endpoint: owner succeeds, other user gets 404, no token gets 401.
- Bad tokens: expired, wrong signature, wrong site, wrong algorithm.
- Limits, claiming twice, and expired guests.
- By hand against a real database: SQL roles, parallel questions, and the full guest-to-user path at phone width.
- The evaluation score must not drop.

## Before launch

- **Domain:** Nishant needs to own one. Not decided yet.
- **Privacy:** check the current Gemini and Groq free-tier terms. Free tiers may allow submitted text to be used to improve their products, which matters once strangers upload files. The upload notice must match what the terms say.
- **Deleting an account** in Clerk deletes that person's Weave data too, through a webhook that is set up at launch.

## Left to the builder

File layout, exact wording, visual styling within the existing look, and how to split up `App.tsx`, which is already over 500 lines.
