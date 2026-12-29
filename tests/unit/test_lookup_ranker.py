"""The ranked lookup's signals and trees (physrag.lookup.ranker; experiments/ranked-lookup)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from physrag.lookup.ranker import Candidate, Ranker, RankerError, Searches, second_signals, signals


def candidate(row: int, name: str, statement: str, *, told: str | None = None) -> Candidate:
    text = f"theorem {name}\nwords\nModule\ntheorem {name} {statement}"
    return Candidate(row, name, "theorem", text, told, (float(row), 0.5))


def test_signals_see_order_in_the_statement_and_the_name() -> None:
    small = candidate(1, "norm_add_le", ": norm (a + b) ≤ norm a + norm b")
    large = candidate(2, "norm_add_ge", ": norm a + norm b ≤ norm (a + b)")
    searches = Searches([1, 2], [(2, 3.0)], [], [1, 2], {1: 0.9, 2: 0.8}, {})
    found = signals("norm (x + y) ≤ norm x + norm y", searches, [small, large])
    # Word for word the two statements share every term; in order, the first matches better.
    assert found["asked_in_statement"][0] == found["asked_in_statement"][1]
    assert found["statement_order"][0] > found["statement_order"][1]
    assert found["query_formal"].tolist() == [1.0, 1.0]
    assert np.isnan(found["words_rank"][0])  # not found by the keyword search
    assert found["keyword_score_gap"][1] == 0.0
    assert found["uses_full"].tolist() == [1.0, 2.0]
    named = signals("norm_add_ge", searches, [small, large])
    assert named["last_named"].tolist() == [0.0, 1.0]
    assert named["query_name_like"].tolist() == [1.0, 1.0]


def test_the_second_signals_add_the_rerankers_view() -> None:
    first = {"a": np.array([1.0, 2.0, 3.0])}
    second = second_signals(first, np.array([0.9, 0.5, 0.1]), [0.1, 0.7, 0.4])
    assert second["read_rank"].tolist() == [3.0, 1.0, 2.0]
    assert second["chosen_rank"].tolist() == [1.0, 2.0, 3.0]
    assert second["read_gap"].tolist() == pytest.approx([0.6, 0.0, 0.3])


def test_trees_of_another_format_or_missing_columns_are_refused(tmp_path: Path) -> None:
    (tmp_path / "ranker.json").write_text(json.dumps({"format": 99}), encoding="utf-8")
    with pytest.raises(RankerError, match="not ranker format"):
        Ranker.load(tmp_path)
    with pytest.raises(RankerError, match="read columns the lookup lacks"):
        Ranker.matrix({"a": np.zeros(2)}, ["a", "b"])
