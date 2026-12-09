"""How much the text of each API-map query appears in its answer's indexed text.

usage: python -I apimap_overlap.py <index store> <repo root>
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from physrag.dense.index import DenseIndex
from physrag.dense.store import live_index
from physrag.lookup.engine import Lookup
from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


store, repo = Path(sys.argv[1]), Path(sys.argv[2])
registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
index = DenseIndex(live_index(store))
lookup = Lookup(index, order, registry.sources)
rows_of: dict[str, list[int]] = {}
for library in order.libraries:
    for low, high in lookup.spans(library.id):
        for row in range(low, high):
            rows_of.setdefault(str(index.rows[row][4]), []).append(row)
WORD = re.compile(r"[a-z0-9]+")
STOP = {
    "the",
    "a",
    "an",
    "of",
    "and",
    "or",
    "to",
    "in",
    "on",
    "for",
    "is",
    "as",
    "by",
    "with",
    "its",
    "it",
    "be",
    "that",
    "this",
}


def words(text: str) -> list[str]:
    return [w for w in WORD.findall(text.lower()) if w not in STOP]


def normal(text: str) -> str:
    return " ".join(WORD.findall(text.lower()))


known = load_known_answers(repo / "benchmarks/query-sets/physlib-api-maps.yaml", order)
show(index.text(rows_of[known[0].answers[0]][0])[:300].replace("\n", " | "))
stats = {False: [], True: []}
for k in known:
    texts = [index.text(r) for a in k.answers for r in rows_of.get(a, [])]
    if not texts:
        continue
    q = normal(k.query)
    verbatim = any(q and q in normal(t) for t in texts)
    qw = set(words(k.query))
    covered = max((len(qw & set(words(t))) / len(qw) for t in texts), default=0.0) if qw else 0.0
    stats[k.held_out].append((verbatim, covered))
for held, label in ((False, "tuning"), (True, "held out")):
    s = stats[held]
    n = len(s)
    show(
        f"{label}: {n} queries; query verbatim in an answer's indexed text: "
        f"{sum(v for v, _ in s)} ({sum(v for v, _ in s) / n:.1%});"
        f" every query word in it: {sum(1 for _, c in s if c == 1.0)} "
        f"({sum(1 for _, c in s if c == 1.0) / n:.1%});"
        f" at least half: {sum(1 for _, c in s if c >= 0.5) / n:.1%}; median share "
        f"{sorted(c for _, c in s)[n // 2]:.2f}"
    )
