"""Ask a running Weave the questions in cases.json, and score the answers.

Run from backend/: python -m evals.run --base-url http://localhost:8001 --delay 5
Exit code 0: finished, whatever the score. 2: incomplete, so there is no score.
"""
import argparse
import json
import sys
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import httpx

from evals.scoring import score

EVALS_DIR = Path(__file__).parent
FIXTURES = ["northwind_report.pdf", "northwind_sales.csv"]
GROUPS = {"PDF": "pdf-", "CSV": "csv-", "Unanswerable": "unanswerable-"}


class IncompleteRun(Exception):
    """Weave could not answer, for example because the LLM quota ran out."""


def read_events(response: httpx.Response) -> Iterator[tuple[str, dict]]:
    """Yield the name and data of each server-sent event."""
    if response.is_error:
        response.read()
        raise IncompleteRun(f"HTTP {response.status_code}: {response.text[:200]}")
    event = ""
    for line in response.iter_lines():
        if line.startswith("event:"):
            event = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            yield event, json.loads(line.removeprefix("data:"))


def upload(client: httpx.Client, collection_id: str, path: Path) -> None:
    """Upload a file and wait until it is ingested."""
    response = client.post("/upload", data={"collection_id": collection_id}, files={"file": (path.name, path.read_bytes())})
    response.raise_for_status()
    job = response.json()
    # Weave falls back to the Default collection when it cannot find the requested one
    if job["collection_id"] != collection_id:
        raise IncompleteRun(f"{path.name} was uploaded to collection {job['collection_id']} by mistake")

    with client.stream("GET", f"/ingest/progress/{job['job_id']}") as progress:
        for _, data in read_events(progress):
            if data["stage"] == "done":
                return
            if data["stage"] == "failed":
                raise IncompleteRun(f"{path.name} was not ingested: {data.get('error')}")
    raise IncompleteRun(f"{path.name}: progress ended early")


def ask(client: httpx.Client, collection_id: str, question: str, history: list[dict]) -> dict:
    """Ask one question, and return the answer with its route and citations."""
    result = {"answer": "", "route": "", "route_reason": "", "searched_for": "", "citations": []}
    body = {"query": question, "collection_id": collection_id, "history": history}
    with client.stream("POST", "/chat", json=body) as response:
        for event, data in read_events(response):
            if event == "routing":
                result.update(
                    route=data["route"], route_reason=data["reason"], searched_for=data.get("standalone_query", ""),
                )
            elif event == "token":
                result["answer"] += data["token"]
            elif event == "citations":
                result["citations"] = data["citations"]
            elif event == "error":
                raise IncompleteRun(data["error"])
            elif event == "done":
                return result
    raise IncompleteRun("The answer ended early")


def delete_collection(client: httpx.Client, collection_id: str) -> None:
    try:
        client.delete(f"/collections/{collection_id}").raise_for_status()
    except httpx.HTTPError as e:
        print(f"WARNING: collection {collection_id} was not deleted: {e}", file=sys.stderr)


def print_totals(results: list[dict]) -> None:
    for name, prefix in {**GROUPS, "Total": ""}.items():
        group = [r for r in results if r["id"].startswith(prefix)]
        print(f"{name}: {sum(not r['failures'] for r in group)}/{len(group)}")


def run(client: httpx.Client, cases: list[dict], delay: float, results_dir: Path) -> int:
    """Ask every question in a temporary collection. Returns the exit code."""
    started = datetime.now().strftime("%Y%m%d-%H%M%S")
    results: list[dict] = []
    collection_id = error = None
    try:
        response = client.post("/collections", json={"name": f"eval-{started}"})
        response.raise_for_status()
        collection_id = response.json()["id"]
        for filename in FIXTURES:
            upload(client, collection_id, EVALS_DIR / "fixtures" / filename)

        for number, case in enumerate(cases):
            if number:
                time.sleep(delay)
            result = ask(client, collection_id, case["question"], case.get("history", []))
            failures = score(case, result["answer"], result["route"], result["citations"])
            results.append({"id": case["id"], "question": case["question"], "failures": failures, **result})
            print(f"{'FAIL' if failures else 'PASS'} {case['id']}" + (f": {'; '.join(failures)}" if failures else ""), flush=True)
    except (IncompleteRun, httpx.HTTPError) as e:
        error = str(e) or type(e).__name__
    finally:
        if collection_id:
            delete_collection(client, collection_id)

    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{started}.json"
    saved = {"started": started, "complete": error is None, "error": error, "results": results}
    path.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")

    if error:
        print(f"INCOMPLETE after {len(results)} of {len(cases)} questions, so there is no score: {error}")
    else:
        print_totals(results)
    print(f"Saved to {path}")
    return 2 if error else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8001")
    parser.add_argument("--delay", type=float, default=5, help="seconds between questions, to stay within LLM rate limits")
    args = parser.parse_args()
    cases = json.loads((EVALS_DIR / "cases.json").read_text(encoding="utf-8"))
    # Answers can take minutes when the LLM is busy
    with httpx.Client(base_url=args.base_url, timeout=httpx.Timeout(180, connect=10)) as client:
        return run(client, cases, args.delay, EVALS_DIR / "results")


if __name__ == "__main__":
    sys.exit(main())
