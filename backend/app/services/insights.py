"""Key metrics for the dashboard cards. Every value is copied from the source or calculated in SQL."""
import json
import re
from typing import List, Optional, Tuple

from app.models.csv_table import ColumnDefinition
from app.services.pdf_parser import ExtractedChunk

MAX_INSIGHTS = 6
SNIPPET_CHARS = 280

# Header words for numbers that mean nothing when added up or averaged
SKIPPED_NAME_PARTS = {"id", "year", "zip", "phone", "code"}
AVERAGED_NAME_PARTS = {"rate", "pct", "percent", "margin", "ratio", "price", "score", "age"}


def select_chunks(chunks: List[ExtractedChunk], max_chars: int = 16000) -> List[ExtractedChunk]:
    """Pick the chunks with the most digits that fit in max_chars, in their original order."""
    by_digits = sorted(
        range(len(chunks)),
        key=lambda i: sum(ch.isdigit() for ch in chunks[i].content),
        reverse=True,
    )
    selected, used = [], 0
    for i in by_digits:
        size = len(chunks[i].content)
        if used + size <= max_chars:
            selected.append(i)
            used += size
    return [chunks[i] for i in sorted(selected)]


def _collapse(text: str) -> str:
    return " ".join(text.split())


def _find_value(value: str, text: str) -> Optional[re.Match]:
    """Find value in text, but not as a fragment of a longer word, number or amount."""
    before = r"(?<!\s[-\u2212])(?<!^[-\u2212])"  # not a negative number missing its sign
    if value[0].isalnum():
        before += r"(?<!\w)(?<!\d[.,])"
    after = ""
    if value[-1].isalnum():
        after = r"(?!\w)(?![.,]\d)"
    if value[-1].isdigit():
        after += r"(?!\s?%)(?!\s(?:percent|hundred|thousand|million|billion|trillion)\b)"
    return re.search(before + re.escape(value) + after, text, flags=re.IGNORECASE)


def _snippet_around(text: str, start: int, end: int) -> str:
    """Up to SNIPPET_CHARS of text around text[start:end], cut between words."""
    if len(text) <= SNIPPET_CHARS:
        return text
    left = max(0, start - max(0, SNIPPET_CHARS - (end - start)) // 2)
    right = min(len(text), left + SNIPPET_CHARS)
    if left > 0:
        space = text.find(" ", left, start)
        left = space + 1 if space != -1 else left
    if right < len(text):
        space = text.rfind(" ", end, right)
        right = space if space != -1 else right
    return text[left:right]


def parse_pdf_insights(raw: str, chunks: List[ExtractedChunk]) -> List[dict]:
    """Read the LLM's JSON and keep only values that appear in the chunk they claim to come from."""
    cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.IGNORECASE)
    try:
        items = json.loads(cleaned)
    except ValueError:
        return []
    if not isinstance(items, list):
        return []

    insights = []
    for item in items:
        if not isinstance(item, dict):
            continue
        metric = _collapse(str(item.get("metric") or ""))
        value = _collapse(str(item.get("value") or ""))
        source = item.get("source")
        if not metric or not value or type(source) is not int or not 1 <= source <= len(chunks):
            continue
        chunk = chunks[source - 1]
        text = _collapse(chunk.content)
        match = _find_value(value, text)
        if not match:
            continue
        insights.append({
            "metric": metric,
            "value": match.group(),
            "page_num": chunk.page_num,
            "snippet": _snippet_around(text, match.start(), match.end()),
        })
    return insights[:MAX_INSIGHTS]


def _name_parts(column: ColumnDefinition) -> set:
    """Lowercase words in a column's name and header, so 'CustomerID' gives 'customer' and 'id'."""
    header_words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", column.original_name)
    return set(column.name.split("_")) | {word.lower() for word in header_words}


def csv_insight_queries(table: str, columns: List[ColumnDefinition]) -> List[Tuple[str, str]]:
    """Build (metric, sql) pairs: the row count, then a total or average per numeric column."""
    queries = [("Rows", f'SELECT COUNT(*) AS value FROM "{table}"')]
    for column in columns:
        parts = _name_parts(column)
        if column.data_type not in ("BIGINT", "NUMERIC") or parts & SKIPPED_NAME_PARTS:
            continue
        if parts & AVERAGED_NAME_PARTS or "%" in column.original_name:
            label, expression = "Average", f'ROUND(AVG("{column.name}"), 2)'
        elif column.data_type == "BIGINT":
            label, expression = "Total", f'SUM("{column.name}")'
        else:
            label, expression = "Total", f'ROUND(SUM("{column.name}"), 2)'
        queries.append((f"{label} {column.original_name}", f'SELECT {expression} AS value FROM "{table}"'))
    return queries[:MAX_INSIGHTS]
