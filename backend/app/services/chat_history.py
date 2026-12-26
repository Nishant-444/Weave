"""Saved chats. One collection is one chat for each owner, because everyone shares the sample collection."""
import json
from typing import List
from uuid import UUID

from app.core.database import db
from app.models.chat import ChatMessage, Citation, RoutingDecision, SavedMessage

FOLLOW_UP_MESSAGES = 6

# Always in order of position: a question and its answer have the same created_at
LOAD_SQL = """
SELECT id, role, content, route, route_reason, searched_for, citations, created_at
FROM messages
WHERE collection_id = $1 AND owner_id = $2
ORDER BY position;
"""

RECENT_SQL = """
SELECT role, content
FROM messages
WHERE collection_id = $1 AND owner_id = $2
ORDER BY position DESC LIMIT $3;
"""

# One statement, so that both are saved or neither is. A guest may have signed up while the answer was written:
# the messages then belong to the account. The lock makes this wait for a claim that is running, or it for this.
SAVE_SQL = """
WITH guest AS (
    SELECT claimed_by FROM guests
    WHERE id = CASE WHEN starts_with($2, 'guest_') THEN substr($2, 7)::uuid END
    FOR SHARE
)
INSERT INTO messages (collection_id, owner_id, role, content, route, route_reason, searched_for, citations)
VALUES
    ($1, COALESCE((SELECT claimed_by FROM guest), $2), 'user', $3, NULL, NULL, NULL, '[]'::jsonb),
    ($1, COALESCE((SELECT claimed_by FROM guest), $2), 'assistant', $4, $5, $6, $7, $8::jsonb);
"""


async def load_messages(collection_id: UUID, owner_id: str) -> List[SavedMessage]:
    """The whole chat, oldest first."""
    rows = await db.fetch_all(LOAD_SQL, collection_id, owner_id)
    return [SavedMessage(**{**row, "citations": json.loads(row["citations"])}) for row in rows]


async def recent_history(collection_id: UUID, owner_id: str) -> List[ChatMessage]:
    """The last messages, oldest first, for understanding a follow-up question."""
    rows = await db.fetch_all(RECENT_SQL, collection_id, owner_id, FOLLOW_UP_MESSAGES)
    return [ChatMessage(role=row["role"], content=row["content"]) for row in reversed(rows)]


async def save_exchange(
    collection_id: UUID,
    owner_id: str,
    question: str,
    answer: str,
    decision: RoutingDecision,
    citations: List[Citation],
) -> None:
    """Save a question together with its finished answer."""
    searched_for = decision.standalone_query if decision.standalone_query != question else None
    await db.execute(
        SAVE_SQL, collection_id, owner_id, question, answer, decision.route, decision.reason, searched_for,
        json.dumps([c.model_dump() for c in citations]),
    )


async def clear_messages(collection_id: UUID, owner_id: str) -> None:
    await db.execute("DELETE FROM messages WHERE collection_id = $1 AND owner_id = $2;", collection_id, owner_id)
