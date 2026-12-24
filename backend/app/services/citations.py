import re
from typing import List

from app.models.chat import Citation

# Matches [1] and [1, 3], or the 【4†L1-L9】 style that Groq models sometimes write
CITATION_PATTERN = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]|【(\d+)[^】]*】")


def cited_only(answer: str, citations: List[Citation]) -> List[Citation]:
    """Return the citations the answer refers to. IDs are unchanged, as the text uses them."""
    cited_ids = {
        int(number)
        for grouped, single in CITATION_PATTERN.findall(answer)
        for number in (grouped or single).split(",")
    }
    return [c for c in citations if c.id in cited_ids]
