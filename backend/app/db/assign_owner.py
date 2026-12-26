"""Give every collection without an owner to one user. These are from before accounts existed.

Start the server once first, which adds the owner column. Then run from backend/:
python -m app.db.assign_owner <Clerk user ID>
"""
import asyncio
import re
import sys

import asyncpg

from app.core.database import db


async def assign_owner(user_id: str) -> int:
    """Returns the number of collections changed. One statement, so it changes all of them or none."""
    result = await db.execute("UPDATE collections SET owner_id = $1 WHERE owner_id IS NULL;", user_id)
    return int(result.split()[-1])


async def main(user_id: str) -> None:
    if not re.fullmatch(r"user_\w+", user_id):
        raise SystemExit("The user ID must start with 'user_'. Copy it from Clerk's dashboard, under Users.")
    try:
        count = await assign_owner(user_id)
    except asyncpg.UniqueViolationError as e:
        raise SystemExit(f"Nothing was changed, because two collections would have the same name. {e.detail}")
    finally:
        await db.disconnect()
    print(f"Collections given to {user_id}: {count}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.db.assign_owner <Clerk user ID>")
    asyncio.run(main(sys.argv[1]))
