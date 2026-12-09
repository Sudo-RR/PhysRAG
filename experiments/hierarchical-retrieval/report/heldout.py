"""The report: candidate recall of the lookup as it is, per library and with one top
10 for all libraries, on the held-out queries.

usage: python -I heldout.py <index store> <cache dir> <repo root>
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

from physrag.dense.commands import index_model, query_embedder
from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import CANDIDATES, Lookup, namespace_first
from physrag.lookup.hierarchy import LIBRARY, NAMESPACE, label_rows
from physrag.lookup.oracle import Branches, libraries_of_rows, similarities
from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


store, cache, repo = (Path(arg) for arg in sys.argv[1:4])
FILES = [
    "benchmarks/known-answers.yaml",
    "benchmarks/query-sets/mathlib-100.yaml",
    "benchmarks/query-sets/mathlib-1000.yaml",
    "benchmarks/query-sets/mathlib-undergrad.yaml",
    "benchmarks/query-sets/mathlib-overview.yaml",
    "benchmarks/query-sets/physlib-api-maps.yaml",
]
started = time.perf_counter()
registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
index = DenseIndex(live_index(store))
lookup = Lookup(index, order, registry.sources)
libraries = libraries_of_rows(lookup)
labels = label_rows(index.rows, libraries, {})
# Namespaces are routed within a library, so each library's part of a namespace is its own branch.
labels["libns"] = [
    None if lib is None else f"{lib}|{ns}"
    for lib, ns in zip(labels[LIBRARY], labels[NAMESPACE], strict=False)
]
branches = Branches(labels)
V = np.asarray(index.vectors)
rows = index.rows
names = [str(r[4]) for r in rows]
show(f"opened in {time.perf_counter() - started:.1f}s", flush=True)

queries = []
for file in FILES:
    for known in load_known_answers(repo / file, order):
        if known.held_out:
            queries.append((file, known))
show(len(queries), "held-out queries", flush=True)

qcache = cache.parent / "hier" / "heldout-vectors.npy"
if qcache.exists():
    Q = np.load(qcache)
else:
    embedder = query_embedder(index, index_model(index), threads=None, cache_dir=cache)
    Q = np.concatenate([embedder.embed([k.query], query=True) for _, k in queries])
    np.save(qcache, Q)
started = time.perf_counter()
S = np.stack([similarities(lookup, Q[i : i + 1]) for i in range(len(queries))])
show(f"scores in {time.perf_counter() - started:.1f}s", flush=True)

by_name: dict[str, list[int]] = {}
for row, name in enumerate(names):
    if libraries[row]:
        by_name.setdefault(name, []).append(row)
lib_code = branches.codes[LIBRARY]
accepted = []
for _, known in queries:
    code = branches.tables[LIBRARY][known.library]
    accepted.append({r for a in known.answers for r in by_name.get(a, ()) if lib_code[r] == code})


# ---- Candidate recall on the held-out queries, for the lookup as it is: per library (its
# own top 10 and best 200), and with one top 10 for all libraries together.
def ranked_in(rows_: np.ndarray, scores: np.ndarray) -> list[int]:
    k = min(CANDIDATES, len(rows_))
    top = np.argpartition(-scores, k - 1)[:k]
    order_ = top[np.lexsort((rows_[top], -scores[top]))]
    hits = [Hit(int(rows_[j]), float(scores[j])) for j in order_]
    return [hit.row for hit in namespace_first(hits, names.__getitem__, CANDIDATES)]


served = np.flatnonzero(np.array([bool(lib) for lib in libraries]))
cuts = (1, 5, 10, 20, 50, 100, 200)
results = {"library": [], "global": []}
for i, (_, known) in enumerate(queries):
    if not accepted[i]:
        continue
    code = branches.tables[LIBRARY][known.library]
    lib_rows = np.flatnonzero(lib_code == code)
    for level, rows_ in (("library", lib_rows), ("global", served)):
        ranked = ranked_in(rows_, S[i][rows_])
        rank = next((p for p, r in enumerate(ranked, start=1) if r in accepted[i]), None)
        results[level].append((known.library == "mathlib", rank))
for level, got in results.items():
    for label, keep in (
        ("all", lambda _: True),
        ("mathlib", lambda m: m),
        ("physics", lambda m: not m),
    ):
        ranks = [r for m, r in got if keep(m)]
        n = len(ranks)
        within = "  ".join(
            f"@{c} {sum(1 for r in ranks if r is not None and r <= c):4}" for c in cuts
        )
        mrr = sum(1 / r for r in ranks if r is not None and r <= 10) / n
        show(f"{level:8} {label:8} {n:4}  {within}  MRR@10 {mrr:.4f}")
