"""How often each declaration is used, counted in its sources' text (experiments/close-gap, step 1).

A name counts each time an identifier is that name, or ends with it after a dot: `Set.mono`
and `hf.mono` both end with `mono`. That is text, not elaboration, so a short name written
inside its namespace counts only under its last part, and a last part that many declarations
share is shared between them when it is read (:func:`log_uses`).
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Final

import numpy as np
from numpy.typing import NDArray

IDENTIFIER: Final = re.compile(r"[^\W\d][\w'!?₀-₉]*(?:\.[^\W\d][\w'!?₀-₉]*)*")


class UseCounts:
    """Identifier counts over the texts given to :meth:`add`."""

    def __init__(self) -> None:
        self.whole: Counter[str] = Counter()
        self.ending: Counter[str] = Counter()

    def add(self, text: str) -> None:
        for found in IDENTIFIER.findall(text):
            self.whole[found] += 1
            parts = found.split(".")
            for start in range(1, len(parts)):
                self.ending[".".join(parts[start:])] += 1

    def of(self, names: Sequence[str]) -> NDArray[np.int32]:
        """For each name, how often it is written in full, and how often its last part is."""
        found = np.zeros((len(names), 2), dtype=np.int32)
        for row, name in enumerate(names):
            last = name.rsplit(".", 1)[-1]
            found[row, 0] = min(self.whole[name] + self.ending[name], 2**31 - 1)
            found[row, 1] = min(self.whole[last] + self.ending[last], 2**31 - 1)
        return found


def log_uses(counts: NDArray[np.int32], names: Iterable[str]) -> NDArray[np.float64]:
    """Two signals per row: ln(1 + uses of the full name), and ln(1 + uses of its last part
    divided among the declarations that share that last part)."""
    lasts = [name.rsplit(".", 1)[-1] for name in names]
    sharing = Counter(lasts)
    shared = np.array([sharing[last] for last in lasts], dtype=np.float64)
    full = np.log1p(counts[:, 0].astype(np.float64))
    part = np.log1p(counts[:, 1].astype(np.float64) / np.maximum(shared, 1.0))
    return np.column_stack([full, part]) if len(lasts) else np.empty((0, 2))
