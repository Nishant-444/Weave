# Quality checks

25 questions with known answers about two invented files. The score comes from code, not from an LLM.

| Questions | Count | Checks |
|---|---|---|
| PDF facts and author | 9 | Answer, route, and the cited page |
| CSV calculations and lookups | 9 | Exact number, route, and the cited file |
| Follow-ups | 4 | A question that needs the earlier messages: 2 about the PDF, 2 about the CSV |
| Change of topic | 1 | A PDF question after a CSV conversation: earlier messages must not affect it |
| Not in the files | 2 | Route, and that no plausible answer is invented |

## Run

Start the backend with `LOCAL_USER_ID=user_eval`, so that no sign-in is needed. Set it only for that process, not in `.env`:

```bash
LOCAL_USER_ID=user_eval QUESTIONS_PER_USER_DAY=0 AI_REQUESTS_PER_DAY=0 AI_REQUESTS_PER_MINUTE=0 uv run uvicorn app.main:app --port 8001
# PowerShell: $env:LOCAL_USER_ID="user_eval"; $env:QUESTIONS_PER_USER_DAY=0; $env:AI_REQUESTS_PER_DAY=0; $env:AI_REQUESTS_PER_MINUTE=0; uv run uvicorn app.main:app --port 8001
```

The zeros turn Weave's own limits off, which would otherwise stop the run partway. Gemini's limits still apply.

Then run this from `backend/`:

```bash
uv run python -m evals.run --base-url http://localhost:8001 --delay 5
```

One run makes about 65 LLM requests and takes about 7 minutes. It also prints the response times. It uses a temporary collection and deletes it at the end.

- **Exit code 0:** finished, whatever the score.
- **Exit code 2:** incomplete, for example because the LLM quota ran out. There is no score.

Full answers and times are saved in `evals/results/`, which Git ignores.

## Scores

| Date | Weave version | PDF | CSV | Not in the files | Total |
|---|---|---|---|---|---|
| 2026-12-24 | Baseline | 9/9 | 9/9 | 2/2 | **20/20** |
| 2026-12-24 | Follow-ups added, vector search only | 9/9 | 9/9 | 2/2 | **20/20** |
| 2026-12-24 | Keyword and vector search combined | 9/9 | 9/9 | 2/2 | **20/20** |
| 2026-12-24 | Same run, with the 5 follow-up questions | 12/12 | 11/11 | 2/2 | **25/25** |
| 2026-12-26 | Accounts, ownership and database roles | 12/12 | 11/11 | 2/2 | **25/25** |
| 2026-12-26 | Saved chats | 12/12 | 11/11 | 2/2 | **25/25** |
| 2026-12-26 | Guest trial and limits. `csv-follow-up-2` failed: the SQL used `quarter > '2024-Q2'` for "the quarter after 2024-Q2" | 12/12 | 10/11 | 2/2 | **24/25** |
| 2026-12-26 | Prompts explain relative periods, such as "the quarter after that" | 12/12 | 11/11 | 2/2 | **25/25** |
| 2026-12-31 | AI-written SQL on its own database login, run 1 | 12/12 | 11/11 | 2/2 | **25/25** |
| 2026-12-31 | The same, run 2 | 12/12 | 11/11 | 2/2 | **25/25** |
| 2026-12-31 | The same, run 3 | 12/12 | 11/11 | 2/2 | **25/25** |

The latest version has no failed cases. Every run used `gemini-3.5-flash-lite`. In the accounts run, a single request went to Groq because Gemini was overloaded; a run just before it stopped after 11 correct answers for the same reason, so it has no score. In the saved chats run, one request went to Groq because other questions were asked at the same time and used up the minute. In the three runs of 2026-12-31, two requests went to Groq because Gemini was overloaded.

Each row is one run, and LLM answers can vary between runs. The files are small and the questions are direct, so a full score shows that nothing basic is broken. It does not show how Weave handles long or messy documents, and the answers alone do not show that combined search is better than vector search. For that, see [Search](#search).

## Response times

From the three runs of 2026-12-31, 75 questions together. The time starts when the question is sent.

| Route | Questions | First word, median | First word, 95th percentile | Whole answer, median | Whole answer, 95th percentile | Slowest |
|---|---|---|---|---|---|---|
| Semantic (PDF) | 42 | 8.8 s | 12.2 s | 8.9 s | 12.4 s | 13.8 s |
| SQL (CSV) | 33 | 11.4 s | 16.8 s | 11.6 s | 17.1 s | 17.7 s |
| All | 75 | 9.2 s | 15.6 s | 9.3 s | 15.9 s | 17.7 s |

| Median per run | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Semantic, whole answer | 9.4 s | 8.7 s | 6.8 s |
| SQL, whole answer | 12.2 s | 8.1 s | 12.5 s |
| 8-page PDF ready | 7.1 s | 6.4 s | 7.3 s |
| 250-row CSV ready | 12.3 s | 19.4 s | 14.3 s |

**Conditions:** the backend ran on a laptop (Ryzen 5 7520U, 16 GB) with its database in Singapore. One database call took about 0.3 s, and the smallest possible Gemini request about 0.8 s. An answer needs many database calls and 2 to 4 Gemini requests, one after another, so nearly all of the time is before the first word. The backend used at most 289 MB of memory. A server in the same region as its database has not been measured.

## Search

This compares the search methods without an LLM, on the sample chat: 8 PDF chunks and 250 CSV rows. It asks the 9 PDF questions that need no earlier messages, and looks for the right page.

```bash
uv run python -m evals.retrieval
```

| Method | First result | In the first 3 | In the first 8 | Mean reciprocal rank |
|---|---|---|---|---|
| Vector | 0.89 | 0.89 | 1.00 | 0.92 |
| Keyword | 0.67 | 1.00 | 1.00 | 0.83 |
| **Combined (used by Weave)** | **0.89** | **1.00** | **1.00** | **0.93** |

Weave gives the first 8 results to the LLM, so on these files every method would find the page. With only 9 questions, one question changes a score by 0.11.

## Change the questions

Questions are in `cases.json`. An optional `history` holds the earlier messages; it must not contain the expected answer. The sample files come from `python -m evals.make_fixtures`. Unit tests check that the expected answers match the files.
