"""Create the sample chat that everyone can read. It uses 1 AI request.

Start the server once first, which creates the tables. Then run from backend/:
python -m app.db.load_sample [--replace]
"""
import argparse
import asyncio
from pathlib import Path
from uuid import UUID

from app.core.database import db
from app.core.ownership import SAMPLE_OWNER
from app.db.deletion import delete_collection_data
from app.services.csv_ingest_pipeline import process_csv_document
from app.services.ingest_pipeline import process_pdf_document
from app.services.ingest_queue import insert_document
from app.services.job_manager import job_manager

NAME = "Sample: Northwind Cycles"
FIXTURES = Path(__file__).parents[2] / "evals" / "fixtures"
FILES = {"northwind_report.pdf": "pdf", "northwind_sales.csv": "csv"}


async def load_file(collection_id: UUID, filename: str, doc_type: str) -> bool:
    content = (FIXTURES / filename).read_bytes()
    async with db.transaction() as conn:
        document_id = str(await insert_document(conn, collection_id, filename, doc_type, len(content)))
    job_id = job_manager.create_job(document_id, SAMPLE_OWNER)
    process = process_pdf_document if doc_type == "pdf" else process_csv_document
    return await process(document_id, str(collection_id), filename, content, job_id)


async def load_sample(replace: bool) -> str:
    old = await db.fetch_val("SELECT id FROM collections WHERE owner_id = $1;", SAMPLE_OWNER)
    if old and not replace:
        return "The sample already exists, so nothing was changed. Use --replace to load it again."

    # It has no owner until both files are ready, so nobody sees it before then
    new = await db.fetch_val("INSERT INTO collections (name) VALUES ($1) RETURNING id;", NAME)
    try:
        for filename, doc_type in FILES.items():
            if not await load_file(new, filename, doc_type):
                raise SystemExit(f"{filename} could not be processed, so the sample was not changed.")
        async with db.transaction() as conn:
            if old:
                await conn.execute("UPDATE messages SET collection_id = $1 WHERE collection_id = $2;", new, old)
                await delete_collection_data(conn, old)
            await conn.execute(f"UPDATE collections SET owner_id = '{SAMPLE_OWNER}' WHERE id = $1;", new)
    except BaseException:
        async with db.transaction() as conn:
            await delete_collection_data(conn, new)
        raise
    return f"The sample is ready: {NAME}"


async def main(replace: bool) -> None:
    try:
        print(await load_sample(replace))
    finally:
        await db.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Create the sample chat that everyone can read.")
    parser.add_argument("--replace", action="store_true", help="load it again if it exists")
    asyncio.run(main(parser.parse_args().replace))
