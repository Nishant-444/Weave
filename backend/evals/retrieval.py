"""Compare vector, keyword and combined search on the sample chat. It only reads, and uses no AI requests.

Load the sample first (python -m app.db.load_sample). Then run from backend/: python -m evals.retrieval
"""
import asyncio
import json
from pathlib import Path

from app.core.database import db
from app.core.ownership import SAMPLE_OWNER
from app.services.embedding import embedding_service
from app.services.ranking import fuse_rankings
from app.services.semantic_engine import CANDIDATES_PER_SEARCH, KEYWORD_SEARCH_SQL, VECTOR_SEARCH_SQL

CASES = Path(__file__).parent / "cases.json"


def rank_of(ranking: list[str], pages: dict[str, tuple], source: tuple) -> int | None:
    """The position of the first chunk from the right page, starting at 1."""
    return next((i for i, chunk_id in enumerate(ranking, start=1) if pages[chunk_id] == source), None)


def summarize(ranks: list[int | None]) -> dict[str, float]:
    """Share of questions whose page is in the first 1, 3 and 8 results, and the mean reciprocal rank."""
    hits = {f"hit@{k}": sum(r is not None and r <= k for r in ranks) / len(ranks) for k in (1, 3, 8)}
    return {**hits, "MRR": sum(1 / r for r in ranks if r) / len(ranks)}


async def main() -> None:
    # Follow-up questions are left out, because an LLM rewrites them before the search
    cases = [c for c in json.loads(CASES.read_text(encoding="utf-8")) if c["page"] and not c.get("history")]
    try:
        collection = await db.fetch_val("SELECT id FROM collections WHERE owner_id = $1;", SAMPLE_OWNER)
        if not collection:
            raise SystemExit("There is no sample yet. Run python -m app.db.load_sample first.")
        ranks: dict[str, list[int | None]] = {"vector": [], "keyword": [], "combined": []}
        for case in cases:
            vector = str(embedding_service.embed_query(case["question"]))
            async with db.transaction() as conn:
                await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
                by_vector = await conn.fetch(VECTOR_SEARCH_SQL, vector, collection, CANDIDATES_PER_SEARCH)
                by_keyword = await conn.fetch(KEYWORD_SEARCH_SQL, case["question"], collection, CANDIDATES_PER_SEARCH)
            pages = {str(r["id"]): (r["source_file"], r["page_num"]) for r in [*by_vector, *by_keyword]}
            rankings = [[str(r["id"]) for r in rows] for rows in (by_vector, by_keyword)]
            for name, ranking in zip(ranks, [*rankings, fuse_rankings(rankings)]):
                ranks[name].append(rank_of(ranking, pages, (case["source_file"], case["page"])))
    finally:
        await db.disconnect()

    print(f"{len(cases)} questions about the PDF")
    for name, values in ranks.items():
        print(f"{name:9}", "  ".join(f"{k} {v:.2f}" for k, v in summarize(values).items()), " ranks", values)


if __name__ == "__main__":
    asyncio.run(main())
