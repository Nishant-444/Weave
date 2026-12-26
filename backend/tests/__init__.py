"""The tests use no database, so a query that a test forgot to replace fails instead of reaching the one in .env."""
import asyncpg


async def refuse_connection(*_, **__):
    raise RuntimeError("tests must not connect to a database")


asyncpg.create_pool = refuse_connection
