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

One run makes about 65 LLM requests and takes a few minutes. It uses a temporary collection and deletes it at the end.

- **Exit code 0:** finished, whatever the score.
- **Exit code 2:** incomplete, for example because the LLM quota ran out. There is no score.

Full answers are saved in `evals/results/`, which Git ignores.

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

Failed cases: none. Every run used `gemini-3.5-flash-lite`. In the accounts run, a single request went to Groq because Gemini was overloaded; a run just before it stopped after 11 correct answers for the same reason, so it has no score. In the saved chats run, one request went to Groq because other questions were asked at the same time and used up the minute.

Each row is one run, and LLM answers can vary between runs. The files are small and the questions are direct, so a full score shows that nothing basic is broken. It does not show how Weave handles long or messy documents, or that combined search is better than vector search: both already score full marks here.

## Change the questions

Questions are in `cases.json`. An optional `history` holds the earlier messages; it must not contain the expected answer. The sample files come from `python -m evals.make_fixtures`. Unit tests check that the expected answers match the files.
