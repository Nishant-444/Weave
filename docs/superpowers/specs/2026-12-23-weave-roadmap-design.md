# Weave: Roadmap and Part 1 Design

**Date:** 2026-12-23
**Status:** Parts 1-4 done. Part 5's read-only demo was built but is replaced by accounts (Part 6). Of Part 6, only the launch is left, and it is on hold. Updated 2026-12-31.
**Relationship to the PRD:** `docs/PRD.md` covers the original 72-hour build. This document covers what comes next.

## Intent

Weave's promise is answers you can check: totals computed by the database and citations taken from retrieval. The order was: fix wrong totals and misleading citations, add the missing headline feature, then put it online.

**Assumption to confirm:** the next audience is employers viewing a portfolio demo. If Weave becomes a product for real users instead, Part 5 needs a new design with accounts.

## Goals

- Every total is correct, or fails visibly.
- AI-written SQL can only read CSV tables in the active collection. It is checked first, and runs on a separate database login.
- Sources shown under an answer are the ones it used.
- A new developer can start the app from the README.

## Non-goals

- Redis/Celery queues, re-ranking models, multi-node scaling.
- A time limit on Gemini calls (Nishant decided against it).

## Constraints

- No RAG frameworks and no ORM (PRD section 8).
- Gemini 3.5 Flash-Lite with Groq as backup, both on free tiers. PDF questions use up to 2 LLM requests; CSV questions use 3, or 4 with a SQL repair.
- Work goes directly on `main`, by Nishant's choice. This replaces PRD section 9.

## Roadmap

Only unfinished parts have a plan in `docs/superpowers/plans/`. Finished plans are in the Git history.

| Part | Status | Outcome | Done when |
|---|---|---|---|
| 1. Trust | Done | Correct totals, isolated SQL, honest citations, working README | Every problem listed under Part 1 below is fixed |
| 2. Insights dashboard | Done | Key metrics appear after upload, each linked to its source (PRD 3.4) | Uploading a PDF or CSV shows cards with working citations, using at most 1 LLM request per PDF and none per CSV |
| 3. Quality checks | Done | About 20 questions with known answers; tests and type checks on GitHub | Score is recorded, and GitHub shows a failure when a test breaks |
| 4. Better chat | Done | Follow-up questions; keyword plus vector search | Follow-ups work, and the Part 3 score does not drop |
| 5. Going live | Replaced by Part 6 | Free public read-only demo with usage limits | Never launched. Step 6.3 removed demo mode, and step 6.4 launches |
| 6.1 Accounts and ownership | Done | People sign in, and see only their own collections | Another user's ID gives 404 everywhere, and AI-written SQL runs as a restricted role |
| 6.2 Saved chats | Done | Chats are still there after a refresh or on another device | A chat looks the same after a refresh, and the evaluation is still 25/25 |
| 6.3 Guests and limits | Done | A visitor can try one file without an account | Guests get one file and 3 questions, and signing up keeps their chat |
| 6.4 Launch | On hold | Weave is public | See its plan |

Part 6 is designed in `2026-12-26-accounts-and-chats-design.md`.

## Part 1 design

### Problems (all fixed)

| Problem | Evidence |
|---|---|
| Wrong totals | Column types come from the first 100 rows. 100 rows of `10` then 100 of `10.50` sums to 1000 instead of 2050, because later decimals become NULL |
| Lost or rejected data | `00123` becomes 123; a 0/1 column becomes BOOLEAN and cannot be summed; values above 2,147,483,647 do not fit INTEGER; a CSV column called `created_at`, `document_id` or `collection_id` clashes with Weave's own columns |
| Collections not isolated | `sanitize_sql_query` checks keywords, not tables. The database role is a member of `pg_read_all_data` |
| Valid questions rejected | The keyword check also matches text inside quotes, such as `'please update the list'` |
| Misleading citations | All retrieved chunks are listed; SQL answers always name the first CSV in the collection, whichever was queried |
| Rules for one book | Author search uses pages 706-708 and the word "gayle" |
| README does not work | It starts the backend on 8000; the frontend proxy uses 8001 |

### Approaches considered for isolating SQL

1. **Parse the SQL and allow only this collection's tables (chosen).** Uses `sqlglot`. Small change, testable without a database. Prototyped against 9 normal queries, all accepted, and 28 hostile or invalid ones; the only two accepted were `current_user` and `version()`, which expose no document data.
2. **A restricted database role per collection.** Strongest, but needs role management on Neon. Needed if Weave gets real user accounts; the Part 5 demo holds only public data.
3. **A longer keyword blocklist.** Rejected: it cannot tell which tables a query reads.

The parser is backed by a read-only transaction with a 10-second database timeout.

### Decisions

- Column types are inferred from every row. Whole numbers use BIGINT, or NUMERIC when too large. 0/1 columns are numbers. Values with leading zeros are text.
- PDF answers list only sources cited in the text. If the answer cites nothing, no sources are shown.
- SQL answers list one source per CSV table actually queried.
