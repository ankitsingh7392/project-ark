"""Worked examples for the retrieval metrics: each number below is checked by hand."""

import pytest
from evals.metrics import hit_at_k, precision_at_k, recall_at_k, reciprocal_rank

# Gold: pages 28 and 58. Retrieved, best first: 21, 28, 28, 58, 3.
GOLD = {("AAPL", "28"), ("MSFT", "58")}
RANKED = [("AAPL", "21"), ("AAPL", "28"), ("AAPL", "28"), ("MSFT", "58"), ("AAPL", "3")]


def test_hit_at_k():
    assert hit_at_k(RANKED, GOLD, 1) == 0.0  # top 1 is p.21
    assert hit_at_k(RANKED, GOLD, 2) == 1.0  # p.28 at rank 2


def test_recall_at_k():
    assert recall_at_k(RANKED, GOLD, 3) == 0.5  # found 28, not 58: 1 of 2
    assert recall_at_k(RANKED, GOLD, 5) == 1.0  # both


def test_recall_needs_gold():
    with pytest.raises(ValueError):
        recall_at_k(RANKED, set(), 5)


def test_precision_at_k():
    assert precision_at_k(RANKED, GOLD, 5) == 3 / 5  # ranks 2, 3, 4 are gold


def test_reciprocal_rank():
    assert reciprocal_rank(RANKED, GOLD) == 0.5  # first gold at rank 2 → 1/2
    assert reciprocal_rank([("X", "1")], GOLD) == 0.0
