# Accounts Step 2: Saved Chats Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A chat is still there after a refresh or on another device.

**Architecture:** Each finished question and answer is saved in one `messages` table, by collection and owner. The server reads its own saved messages for follow-up questions, instead of trusting history sent by the page.

**Tech Stack:** FastAPI, asyncpg, React

**Spec:** `docs/superpowers/specs/2026-12-26-accounts-and-chats-design.md` ("Saved chats")

**Needs:** step 1 finished (`2026-12-26-accounts-step-1-ownership.md`). It provides `Caller(owner_id)`, `current_caller`, `get_collection(collection_id, caller)`, `apiFetch` and `readEvents`. `get_collection` takes the ID as text and returns a row whose `id` is a `UUID`.

## Global Constraints

- The Global Constraints of step 1 apply, except the rule about pushing.
- Question and answer are saved together once the answer is complete. Failed answers, and answers cut off by closing the page, are not saved.
- The last 6 messages are used for follow-up questions.
- `pnpm lint` and `pnpm build` both check the types.
- API tests use `sign_in(self)` from `tests/helpers.py`. Add every new endpoint to `WITH_ID` in `test_ownership.py`, which then checks 401 and 404; a test fails until you do.

## Review Focus

1. Switching chats quickly: a slow response never shows one chat's messages in another (Task 2).
2. The database fails just after the answer: the answer stays on screen, with a note that it was not saved (Tasks 1 and 2).
3. Question and answer saved at the same instant come back in the right order (Task 1).
4. A source from a deleted document still opens with its snippet (Task 2).
5. Clearing while an answer is arriving: the button is disabled, so the answer cannot reappear later (Task 2).

## Built differently from this plan

- **One statement saves both messages**, so there is no separate transaction. The order was checked on the real database, in a transaction that was rolled back.
- **The saved messages are read before the question is counted**, so a database failure uses no question.
- **Local mode without `history`** saves and loads like an account, so the page works there too. Only a request that brings its own `history` is not saved.
- **`useChat` also returns `loadFailed` and `reload`.** A chat that cannot be loaded says so and offers "Try again", because an empty chat would look deleted.
- **An answer that stops without a `done` event** is shown as an error. Before, its dots stayed on screen.
- **Clear** is also disabled in demo mode, where the server refuses it, and while messages are loading.
- **Switching chats while an answer is arriving** stops it, so neither the question nor the answer is saved, the same as closing the page.
- **Opening the full document from an old source**, which the spec mentions, does not exist in the page. A source opens its snippet only.
- **`test_query_router.py`** changed too, because it sent its own `history`.
- **Found by the independent review, and fixed:** the save starts as soon as the answer is complete, and continues if the page is closed at that moment. It has a limit of 10 seconds. If the connection is lost after the sources arrive, the answer stays, with "The connection was lost, so this answer may not have been saved."
- **Found by the review, and left as they are:** the "not saved" note does not say that follow-up questions ignore that answer; an empty answer from the AI shows an empty bubble with the "not saved" note.

---

### Task 1: Save and return messages

**Files:** Create `backend/app/services/chat_history.py`, `backend/app/api/messages.py`; Modify `backend/app/db/schema.py`, `backend/app/api/__init__.py`, `backend/app/api/chat.py`, `backend/app/models/chat.py`; Test `backend/tests/test_chat_history.py`, and update `test_chat_errors.py`, `test_usage.py`

**Interfaces:** Produces
- `async load_messages(collection_id: UUID, owner_id: str) -> list[SavedMessage]`, oldest first
- `async recent_history(collection_id: UUID, owner_id: str) -> list[ChatMessage]`: the last 6, oldest first
- `async save_exchange(collection_id: UUID, owner_id: str, question: str, answer: str, decision: RoutingDecision, citations: list[Citation]) -> None`
- `async clear_messages(collection_id: UUID, owner_id: str) -> None`
- `SavedMessage`: `id`, `role`, `content`, `route`, `route_reason`, `searched_for`, `citations`, `created_at`
- `GET /collections/{id}/messages` and `DELETE /collections/{id}/messages` (204)
- The `done` event gains `saved: bool`

- [x] **Step 1: Schema.** Table `messages` as in the spec, plus `position BIGINT GENERATED ALWAYS AS IDENTITY`. Both messages of a pair have the same `created_at`, so only `position` gives their order. `collection_id` references `collections` with `ON DELETE CASCADE`. Index `(collection_id, owner_id, position)`.
- [x] **Step 2: Tests:**
  - `test_finished_answer_is_saved_with_its_question`: one transaction, question first; only the cited sources are stored
  - `test_failed_answer_is_not_saved`, `test_empty_answer_is_not_saved`, and `test_closed_page_saves_nothing`: closing the event stream after the first token saves nothing
  - `test_save_failure_still_finishes_the_answer`: the events end with `citations`, then `done` with `saved: false`, and the error is logged
  - `test_history_comes_from_saved_messages`: `route_query` receives the saved messages, and ignores a `history` in the request
  - `test_local_mode_uses_history_from_the_request`: with `local_user_id` set, a request containing `history`, even an empty list, uses it and saves nothing. The evaluation depends on this
  - `test_messages_are_read_by_collection_and_owner`: both are parameters of the load, history and clear queries
  - `test_someone_elses_chat_returns_404`, for `GET` and `DELETE`
  - `test_messages_are_ordered_by_position`
- [x] **Step 3: Implement.** Save after the last token and before `done`. `searched_for` is stored only when it differs from the question.
- [x] **Step 4: Run all backend tests.** Expected: `OK`.
- [x] **Step 5: Commit** `feat: save chats`

### Task 2: Show saved chats

**Files:** Create `frontend/src/hooks/useChat.ts`; Modify `frontend/src/App.tsx`, `components/ChatPanel.tsx`, `components/Header.tsx`, `types/index.ts`

**Interfaces:** Produces `useChat(collectionId: string | undefined)`, returning `{ messages, isLoading, isStreaming, send(query: string), clear() }`

- [x] **Step 1: Move all chat code** from `App.tsx` into `useChat`, with no change in behaviour. Keep stopping requests when the app closes (`lifetime` in `App.tsx`), so that nothing continues after signing out. Run `pnpm build`.
- [x] **Step 2: Load messages** when the collection changes. Cancel the previous request, and ignore a response for a collection that is no longer open. Show a loading state, so that a saved chat does not first look empty.
- [x] **Step 3: Stop sending `history`.**
- [x] **Step 4: Clear** asks "Delete all messages in this chat? Your documents are kept.", then calls the server. It is disabled while an answer is arriving and when there are no messages.
- [x] **Step 5: When `saved` is false**, show under the answer: "This answer could not be saved, so it will disappear when you refresh."
- [x] **Step 6: Run** `pnpm lint` and `pnpm build`. Expected: no errors.
- [x] **Step 7: Check in the browser:** ask a PDF and a CSV question, then refresh: text, route, sources and SQL look the same. A follow-up works after a refresh. Switch chats quickly. Delete a document, then open an old source that cites it. Clear, then refresh. Open the same chat in a second browser. (A second tab was used, not a second browser. "Not saved" and failed requests were simulated in the page.)
- [x] **Step 8: Run the evaluation** in local mode, as in step 1. Expected: 25/25.
- [x] **Step 9: Update the README** endpoint list and tables. Commit `feat: show saved chats`
