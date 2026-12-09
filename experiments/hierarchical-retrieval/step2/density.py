"""Step 2: neighbour-vote routing on the tuning queries. Its routing recall, and the
votes as a prior end to end.

usage: python -I density.py <index store> <cache dir> <repo root>
"""

from __future__ import annotations

import math
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from physrag.dense.commands import index_model, query_embedder
from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import CANDIDATES, Lookup, namespace_first
from physrag.lookup.hierarchy import FRAMEWORK, LIBRARY, NAMESPACE, SUBJECT, label_rows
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
        if not known.held_out:
            queries.append((file, known))
show(len(queries), "tuning queries", flush=True)

qcache = cache.parent / "hier" / "tuning-vectors.npy"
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


def prototypes(level: str) -> np.ndarray:
    codes = branches.codes[level]
    count = len(branches.tables[level])
    sums = np.zeros((count, V.shape[1]), dtype=np.float64)
    served = codes >= 0
    order_ = np.argsort(codes[served], kind="stable")
    rows_ = np.flatnonzero(served)[order_]
    sorted_codes = codes[rows_]
    starts = np.flatnonzero(np.r_[True, sorted_codes[1:] != sorted_codes[:-1]])
    sums[sorted_codes[starts]] = np.add.reduceat(V[rows_].astype(np.float64), starts, axis=0)
    norms = np.linalg.norm(sums, axis=1, keepdims=True)
    return (sums / np.where(norms == 0, 1, norms)).astype(np.float32)


levels = {"subject": SUBJECT, "framework": FRAMEWORK, "namespace": "libns"}
protos = {key: prototypes(level) for key, level in levels.items()}
# Which branches each library holds, per level.
library_branches = {}
for key, level in levels.items():
    codes = branches.codes[level]
    for library in order.libraries:
        mask = lib_code == branches.tables[LIBRARY][library.id]
        library_branches[key, library.id] = np.unique(codes[mask])
rows_of = {}
for key, level in levels.items():
    codes = branches.codes[level]
    served = np.flatnonzero(codes >= 0)
    srt = served[np.argsort(codes[served], kind="stable")]
    bounds = np.flatnonzero(np.r_[True, codes[srt][1:] != codes[srt][:-1], True])
    rows_of[key] = {
        int(codes[srt[bounds[i]]]): srt[bounds[i] : bounds[i + 1]] for i in range(len(bounds) - 1)
    }


# Each branch's votes: how many of the library's K nearest rows it holds.
def votes(i: int, key: str, top: np.ndarray, weighted: bool) -> Counter:
    codes = branches.codes[levels[key]][top]
    if not weighted:
        return Counter(codes.tolist())
    tally: Counter = Counter()
    for code, score in zip(codes.tolist(), S[i][top].tolist(), strict=False):
        tally[code] += math.exp((score - 1.0) / 0.05)
    return tally


def library_top(i: int, k: int) -> np.ndarray:
    known = queries[i][1]
    lib_rows = np.flatnonzero(lib_code == branches.tables[LIBRARY][known.library])
    scores = S[i][lib_rows]
    k = min(k, len(lib_rows))
    return lib_rows[np.argpartition(-scores, k - 1)[:k]]


show(
    "\nrouting recall by neighbour votes (answer's branch among the B branches with most of the "
    "top K)"
)
for key in ("subject", "framework", "namespace"):
    for k in (200, 1000):
        hits = dict.fromkeys((1, 3, 5, 10, 20), 0)
        for i in range(len(queries)):
            if not accepted[i]:
                continue
            tally = votes(i, key, library_top(i, k), weighted=False)
            ranked = [code for code, _ in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))]
            wanted = {int(branches.codes[levels[key]][r]) for r in accepted[i]}
            position = next((p for p, c in enumerate(ranked, start=1) if c in wanted), None)
            for b in hits:
                hits[b] += position is not None and position <= b
        show(
            f"  {key:10} K={k:5} " + "  ".join(f"@{b}:{hits[b] / len(queries):.3f}" for b in hits),
            flush=True,
        )


def rank_of(i: int, key: str | None, beta: float, k: int, weighted: bool) -> int | None:
    if not accepted[i]:
        return None
    top = library_top(i, max(k, CANDIDATES))
    scores = S[i][top].astype(np.float64)
    if key is not None:
        pool = library_top(i, k)
        tally = votes(i, key, pool, weighted)
        codes = branches.codes[levels[key]][top]
        inside = np.array([tally.get(int(c), 0) for c in codes], dtype=np.float64)
        in_pool = np.isin(top, pool)
        own = np.zeros(len(top))
        if weighted:
            own[in_pool] = np.exp((S[i][top][in_pool] - 1.0) / 0.05)
        else:
            own[in_pool] = 1.0
        scores = scores + beta * np.log1p(np.maximum(inside - own, 0))
    order_ = np.lexsort((top, -scores))[:CANDIDATES]
    hits = [Hit(int(top[j]), float(scores[j])) for j in order_]
    for position, hit in enumerate(namespace_first(hits, names.__getitem__, CANDIDATES), start=1):
        if hit.row in accepted[i]:
            return position
    return None


def totals(ranks: list[int | None]) -> str:
    n = len(ranks)
    found = [sum(1 for r in ranks if r is not None and r <= c) for c in (1, 5, 10, 200)]
    mrr = sum(1 / r for r in ranks if r is not None and r <= 10) / n
    return (
        f"first {found[0]:4} top5 {found[1]:4} top10 {found[2]:4} top200 {found[3]:4} MRR {mrr:.3f}"
    )


show("\nend to end: cosine + beta * ln(1 + other rows of its branch among the library's K nearest)")
show(
    f"  {'cosine only':42} "
    f"{totals([rank_of(i, None, 0, CANDIDATES, False) for i in range(len(queries))])}"
)
for key in ("subject", "framework", "namespace"):
    for k in (200, 1000):
        for beta in (0.005, 0.01, 0.02, 0.04):
            ranks = [rank_of(i, key, beta, k, False) for i in range(len(queries))]
            show(f"  {f'{key} K={k} beta={beta}':42} {totals(ranks)}", flush=True)
show(f"\ndone in {time.perf_counter() - started:.1f}s")
