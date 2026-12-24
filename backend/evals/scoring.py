"""Score an answer against a case from cases.json, without an LLM."""
import re
from decimal import Decimal, InvalidOperation
from typing import Optional

from app.services.citations import CITATION_PATTERN

NUMBER_PATTERN = re.compile(r"(?<![\w.,])(?<!\w-)-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w]|[.,]\d)")


def _to_number(text: str) -> Optional[Decimal]:
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def _clean(text: str) -> str:
    """Remove citation markers, and the special spaces and hyphens that LLMs like to write."""
    text = CITATION_PATTERN.sub(" ", text)
    text = re.sub(r"(?<=\d)[\u00a0\u2009\u202f](?=\d{3}(?!\d))", ",", text)
    text = re.sub(r"[\u2010\u2011\u2212]", "-", text)
    return re.sub(r"\s+", " ", text)


def contains(answer: str, expected: str) -> bool:
    """Whether the answer has this number in any format, or this text as whole words."""
    answer = _clean(answer)
    number = _to_number(expected)
    if number is not None:
        return any(_to_number(found) == number for found in NUMBER_PATTERN.findall(answer))
    return re.search(rf"(?<!\w){re.escape(expected)}(?!\w)", answer, re.IGNORECASE) is not None


def score(case: dict, answer: str, route: str, citations: list[dict]) -> list[str]:
    """Return the reasons this answer is wrong. An empty list means it passed."""
    failures = []
    if not answer.strip():
        failures.append("empty answer")
    if route != case["route"]:
        failures.append(f"route was {route}, expected {case['route']}")
    failures += [f"missing: {text}" for text in case["must_include"] if not contains(answer, text)]
    failures += [f"must not include: {text}" for text in case["must_not_include"] if contains(answer, text)]

    source_file, page = case["source_file"], case["page"]
    if source_file and not any(
        c["source_file"] == source_file and page in (None, c["page_num"]) for c in citations
    ):
        failures.append(f"no citation of {source_file}" + (f" page {page}" if page else ""))
    return failures
