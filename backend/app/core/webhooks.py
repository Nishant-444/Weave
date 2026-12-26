"""Messages from Clerk about accounts. They are signed the way Svix does it, with a secret only Clerk knows."""
import base64
import binascii
import hashlib
import hmac
import json
from collections.abc import Mapping

from app.core.config import get_settings
from app.core.database import db
from app.db.deletion import delete_collection_data

MAX_AGE_SECONDS = 300  # so that an old message cannot be sent again later


class InvalidWebhook(Exception):
    """The message does not come from Clerk, or cannot be checked."""


def verify_webhook(headers: Mapping[str, str], body: bytes, now: float) -> object:
    """Return the message, or raise InvalidWebhook."""
    secret = get_settings().clerk_webhook_secret
    try:
        key = base64.b64decode(secret.get_secret_value().removeprefix("whsec_") if secret else "", validate=True)
    except binascii.Error:
        key = b""
    if not key:
        raise InvalidWebhook("CLERK_WEBHOOK_SECRET is missing or not valid")

    message_id, sent = headers.get("svix-id", ""), headers.get("svix-timestamp", "")
    if not message_id or not sent.isdecimal() or abs(now - int(sent)) > MAX_AGE_SECONDS:
        raise InvalidWebhook("its ID is missing, or its time is missing or too far from now")

    digest = hmac.new(key, f"{message_id}.{sent}.".encode() + body, hashlib.sha256).digest()
    expected = b"v1," + base64.b64encode(digest)
    # There are several while the secret is being replaced
    if not any(hmac.compare_digest(given.encode(), expected) for given in headers.get("svix-signature", "").split()):
        raise InvalidWebhook("its signature is wrong")
    try:
        return json.loads(body)
    except ValueError:
        raise InvalidWebhook("it is not JSON")


async def delete_user_data(user_id: str) -> int:
    """Delete everything a user has, and return the number of chats. Repeating it is harmless."""
    async with db.transaction() as conn:
        # First, in the same order as claiming a trial, so that the two wait for each other
        await conn.execute("DELETE FROM guests WHERE claimed_by = $1;", user_id)
        collections = await conn.fetch("SELECT id FROM collections WHERE owner_id = $1;", user_id)
        for collection in collections:
            await delete_collection_data(conn, collection["id"])
        await conn.execute("DELETE FROM messages WHERE owner_id = $1;", user_id)  # in the sample
        await conn.execute(
            "DELETE FROM usage_counts WHERE key = ANY($1::text[]);",
            [f"{kind}:{user_id}" for kind in ("questions", "returned", "uploads")])
    return len(collections)
