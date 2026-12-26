"""People who try Weave without an account. A guest owns a chat in the same way as a user, for 24 hours.

Everything that changes a guest's data locks the guest's row first, so that data is never deleted while it is
being moved to an account.
"""
import asyncio
import hashlib
import logging
import secrets
import time
from collections import deque
from typing import Optional, Set, Tuple
from uuid import UUID

from app.core.database import db
from app.core.usage import LimitReached
from app.db.deletion import delete_collection_data
from app.services.job_manager import job_manager

logger = logging.getLogger("uvicorn.error")

CREATIONS_PER_MINUTE = 30  # for everyone together, so that a script cannot fill the table
MAX_NAME_LENGTH = 100
CLEAN_UP_SECONDS = 3600

CREATE_SQL = """
INSERT INTO guests (token_hash, expires_at)
VALUES ($1, NOW() + INTERVAL '24 hours')
RETURNING questions_used, uploads_used, expires_at;
"""

FIND_SQL = "SELECT id FROM guests WHERE token_hash = $1 AND expires_at > NOW() AND claimed_by IS NULL;"

# A question asked just before the trial ended may still be answered and saved, so wait a little
EXPIRED_SQL = "SELECT id FROM guests WHERE expires_at < NOW() - INTERVAL '10 minutes' ORDER BY expires_at;"

recent_creations: deque[float] = deque()


def hash_token(token: str) -> str:
    """Tokens are long and random, so a fast hash is enough."""
    return hashlib.sha256(token.encode()).hexdigest()


def owner_id_of(guest_id: UUID) -> str:
    return f"guest_{guest_id}"


async def create_guest() -> Tuple[str, dict]:
    """Returns the token, which is stored nowhere else, and the new guest."""
    now = time.monotonic()
    while recent_creations and now - recent_creations[0] >= 60:
        recent_creations.popleft()
    if len(recent_creations) >= CREATIONS_PER_MINUTE:
        raise LimitReached("busy", "Weave is busy. Please try again in a few minutes.")
    recent_creations.append(now)

    token = secrets.token_urlsafe(32)
    return token, await db.fetch_one(CREATE_SQL, hash_token(token))


async def find_guest(token: str) -> Optional[str]:
    """The guest's owner ID, or None when the token is unknown, expired or claimed."""
    guest_id = await db.fetch_val(FIND_SQL, hash_token(token))
    return owner_id_of(guest_id) if guest_id else None


def free_name(name: str, taken: Set[str]) -> str:
    """The name, with a number if it is taken. taken holds lowercase names."""
    candidate, number = name, 2
    while candidate.lower() in taken:
        suffix = f" ({number})"
        candidate = name[:MAX_NAME_LENGTH - len(suffix)] + suffix
        number += 1
    return candidate


async def claim_guest(token: str, user_id: str) -> Optional[UUID]:
    """Give the guest's chat and messages to a user, and return the chat's ID.

    Raises LookupError if this user cannot have them. Returns None if there is no chat. Repeating it gives the
    same answer.
    """
    collection_id = None
    async with db.transaction() as conn:
        guest = await conn.fetchrow(
            "SELECT id, claimed_by, claimed_collection, expires_at <= NOW() AS is_expired "
            "FROM guests WHERE token_hash = $1 FOR UPDATE;",
            hash_token(token),
        )
        if guest and guest["claimed_by"] == user_id:
            return guest["claimed_collection"]
        if not guest or guest["claimed_by"] or guest["is_expired"]:
            raise LookupError("no guest to claim")

        owner_id = owner_id_of(guest["id"])
        by_owner = "SELECT id, name FROM collections WHERE owner_id = $1;"
        theirs = await conn.fetch(by_owner, owner_id)
        taken = {row["name"].lower() for row in await conn.fetch(by_owner, user_id)} if theirs else set()
        for row in theirs:
            name = free_name(row["name"], taken)
            taken.add(name.lower())
            await conn.execute(
                "UPDATE collections SET owner_id = $1, name = $2 WHERE id = $3;", user_id, name, row["id"])
            collection_id = row["id"]
        await conn.execute("UPDATE messages SET owner_id = $1 WHERE owner_id = $2;", user_id, owner_id)
        await conn.execute(
            "UPDATE guests SET claimed_by = $1, claimed_collection = $2 WHERE id = $3;",
            user_id, collection_id, guest["id"])
    job_manager.change_owner(owner_id, user_id)
    return collection_id


async def delete_expired_guests() -> int:
    """Delete expired guests with everything they own. A claimed guest owns nothing any more."""
    count = 0
    for row in await db.fetch_all(EXPIRED_SQL):
        guest_id = row["id"]
        try:
            async with db.transaction() as conn:
                if not await conn.fetchval("SELECT id FROM guests WHERE id = $1 FOR UPDATE;", guest_id):
                    continue
                owner_id = owner_id_of(guest_id)
                for collection in await conn.fetch("SELECT id FROM collections WHERE owner_id = $1;", owner_id):
                    await delete_collection_data(conn, collection["id"])
                await conn.execute("DELETE FROM messages WHERE owner_id = $1;", owner_id)  # in the sample
                await conn.execute("DELETE FROM guests WHERE id = $1;", guest_id)
            count += 1
        except Exception as e:
            logger.error(f"Could not delete expired guest {guest_id}: {e!r}")
    return count


async def clean_up_hourly() -> None:
    """Runs from the start of the server until it stops. A sleeping server catches up when it wakes."""
    while True:
        try:
            if count := await delete_expired_guests():
                logger.info(f"Expired guests deleted: {count}")
            await db.execute("DELETE FROM usage_counts WHERE day < CURRENT_DATE - 30;")
        except Exception as e:
            logger.error(f"Clean-up failed, and will be tried again: {e!r}")
        await asyncio.sleep(CLEAN_UP_SECONDS)
