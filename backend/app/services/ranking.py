from typing import Dict, List


def fuse_rankings(rankings: List[List[str]], k: int = 60) -> List[str]:
    """
    Combine ranked lists of IDs with reciprocal rank fusion, best first.
    It uses positions only, because the scores of different search methods are not comparable.
    Ties keep the order in which IDs first appear.
    """
    scores: Dict[str, float] = {}
    for position in range(max(map(len, rankings), default=0)):
        for ranking in rankings:
            if position < len(ranking):
                item = ranking[position]
                scores[item] = scores.get(item, 0.0) + 1 / (k + position + 1)
    return sorted(scores, key=lambda item: scores[item], reverse=True)
