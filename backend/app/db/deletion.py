from uuid import UUID

from app.db.sql_roles import drop_role


async def delete_collection_data(conn, collection_id: UUID) -> None:
    """Delete a collection with its documents, chunks, insights, messages, CSV tables and role. Needs a transaction."""
    # A CSV being registered at the same moment waits for this, or this waits for it
    await conn.execute("SELECT 1 FROM collections WHERE id = $1 FOR UPDATE;", collection_id)

    # Each CSV has its own table, which the cascade below does not reach.
    # If the server stopped while loading a CSV, its table is not in csv_tables.
    tables = await conn.fetch(
        "SELECT table_name FROM csv_tables WHERE collection_id = $1 "
        "UNION SELECT 'csv_doc_' || replace(id::text, '-', '') FROM documents "
        "WHERE collection_id = $1 AND type = 'csv';",
        collection_id,
    )
    for table in tables:
        await conn.execute(f'DROP TABLE IF EXISTS "{table["table_name"]}";')

    await drop_role(conn, collection_id)
    await conn.execute("DELETE FROM collections WHERE id = $1;", collection_id)
