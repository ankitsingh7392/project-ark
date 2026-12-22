"""Retrieval metrics. Pure functions over ranked results, so they are unit-tested by hand.

`ranked` is what the retriever returned, best first, as one key per result (here a
(document, page) pair). `gold` is the set of keys the golden set marks as correct.
Several chunks can come from the same page, so `ranked` may repeat a key.
"""

from collections.abc import Hashable, Sequence


def hit_at_k(ranked: Sequence[Hashable], gold: set, k: int) -> float:
    """1.0 if any gold key is in the top k, else 0.0. Primary for lookups: one page that
    states the figure is enough to answer."""
    return 1.0 if any(r in gold for r in ranked[:k]) else 0.0


def recall_at_k(ranked: Sequence[Hashable], gold: set, k: int) -> float:
    """Share of the gold keys found in the top k. Primary for multi-hop and comparative
    questions, which need every page."""
    if not gold:
        raise ValueError("recall is undefined without gold keys")
    return len(gold & set(ranked[:k])) / len(gold)


def precision_at_k(ranked: Sequence[Hashable], gold: set, k: int) -> float:
    """Share of the top k results that are gold (a repeated page counts each time)."""
    top = ranked[:k]
    return sum(r in gold for r in top) / k


def reciprocal_rank(ranked: Sequence[Hashable], gold: set) -> float:
    """1 / rank of the first gold result (rank counted from 1), 0.0 if none. The mean
    over questions is MRR."""
    for rank, r in enumerate(ranked, start=1):
        if r in gold:
            return 1.0 / rank
    return 0.0
