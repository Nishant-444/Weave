# Weave: Roadmap and Part 1 Design

**Date:** 2026-12-23
**Status:** Draft, waiting for Nishant's approval
**Relationship to the PRD:** `docs/PRD.md` covers the original 72-hour build. This document covers what comes next.

## Intent

Weave's promise is answers you can check: totals computed by the database and citations taken from retrieval. The app runs, but some totals can be wrong and some citations misleading. Fix that first, then add the missing headline feature, then put it online.

**Assumption to confirm:** the next audience is employers viewing a portfolio demo. If Weave becomes a product for real users instead, Part 5 moves ahead of Part 2.

## Goals

- Every total is correct, or fails visibly.
- AI-written SQL can only read CSV tables in the active collection.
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

Each part has its own plan in `docs/superpowers/plans/`. Plans 2-5 were written before the earlier parts were built, so re-check each one against the code before starting it.

| Part | Outcome | Done when |
|---|---|---|
| 1. Trust | Correct totals, isolated SQL, honest citations, working README | Part 1 plan complete |
| 2. Insights dashboard | Key metrics appear after upload, each linked to its source (PRD 3.4) | Uploading a PDF or CSV shows cards with working citations, using at most 1 LLM request per PDF and none per CSV |
| 3. Quality checks | About 20 questions with known answers; tests and type checks on GitHub | Score is recorded, and GitHub shows a failure when a test breaks |
| 4. Better chat | Follow-up questions; keyword plus vector search | Follow-ups work, and the Part 3 score does not drop |
| 5. Going live | Free public read-only demo with usage limits | Visitors can ask questions, but cannot change data or drain the quota |

**Known issues assigned to later parts**

- Part 4: vector search filters by collection after the index scan, so a small collection in a large database may return too few results.
- Part 5: uploads have no size limit; raw internal errors are shown to users.

## Part 1 design

### Problems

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
- Existing CSVs must be uploaded again to get corrected types. The Default collection is currently empty.
