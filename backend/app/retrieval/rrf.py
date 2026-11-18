from __future__ import annotations

from collections import defaultdict
from typing import Hashable, Iterable


def reciprocal_rank_fusion(*ranked_lists: Iterable[Hashable], k: int = 60) -> dict[Hashable, float]:
    scores: dict[Hashable, float] = defaultdict(float)
    for ranked in ranked_lists:
        for rank, item in enumerate(ranked, start=1):
            scores[item] += 1.0 / (k + rank)
    return dict(scores)


def ordered_fusion(*ranked_lists: Iterable[Hashable], k: int = 60) -> list[tuple[Hashable, float]]:
    scores = reciprocal_rank_fusion(*ranked_lists, k=k)
    return sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))
