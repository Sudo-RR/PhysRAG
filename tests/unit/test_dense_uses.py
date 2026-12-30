"""Use counts read text only, and are shared out by last part (experiments/close-gap, step 1)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from physrag.dense.uses import UseCounts, log_uses


def test_full_names_and_last_parts_are_counted_from_text() -> None:
    counts = UseCounts()
    counts.add(
        "theorem a : x := by\n  exact (hf.mono h).trans Set.mono foo_bar\nopen Set in mono\n"
    )
    found = counts.of(["Set.mono", "foo_bar", "Other.mono", "absent"])
    assert found.tolist() == [[1, 3], [1, 1], [0, 3], [0, 0]]


def test_a_shared_last_part_is_divided_among_the_names_that_share_it() -> None:
    signals = log_uses(np.array([[2, 6], [0, 6], [0, 0]], dtype=np.int32), ["A.f", "B.f", "g"])
    assert signals[:, 0].tolist() == pytest.approx([math.log1p(2), 0.0, 0.0])
    assert signals[:, 1].tolist() == pytest.approx([math.log1p(3), math.log1p(3), 0.0])
