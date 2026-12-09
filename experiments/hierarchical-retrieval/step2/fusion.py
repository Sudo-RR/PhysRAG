"""Step 2: rank fusion of the library's ranking with a ranking within routed branches,
with a perfect router and with neighbour votes, on the tuning queries.

usage: python -I fusion.py <index store> <cache dir> <repo root>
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


def boosted(rows: np.ndarray, scores: np.ndarray) -> list[int]:
    """The rows in the lookup's order: best 200 by score, then the namespace boost."""
    k = min(CANDIDATES, len(rows))
    top = np.argpartition(-scores, k - 1)[:k]
    order_ = top[np.lexsort((rows[top], -scores[top]))]
    hits = [Hit(int(rows[j]), float(scores[j])) for j in order_]
    return [hit.row for hit in namespace_first(hits, names.__getitem__, CANDIDATES)]


def route(i: int, key: str, how: str, width: int) -> list[int]:
    """The codes of the routed branches, best first; the oracle takes every answer's."""
    if how == "oracle":
        return sorted({int(branches.codes[levels[key]][r]) for r in accepted[i]})
    tally = votes(i, key, library_top(i, CANDIDATES), weighted=False)
    return [code for code, _ in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))][:width]


def fused_rank(i: int, key: str | None, how: str, width: int, weight: float, k: int) -> int | None:
    if not accepted[i]:
        return None
    known = queries[i][1]
    lib_rows = np.flatnonzero(lib_code == branches.tables[LIBRARY][known.library])
    first = boosted(lib_rows, S[i][lib_rows])
    fused: dict[int, float] = {row: 1 / (k + r) for r, row in enumerate(first, start=1)}
    if key is not None:
        members = np.concatenate([rows_of[key][c] for c in route(i, key, how, width)])
        second = boosted(members, S[i][members])
        for r, row in enumerate(second, start=1):
            fused[row] = fused.get(row, 0.0) + weight / (k + r)
    ranked = sorted(fused, key=lambda row: (-fused[row], row))[:CANDIDATES]
    for position, row in enumerate(ranked, start=1):
        if row in accepted[i]:
            return position
    return None


def totals(ranks: list[int | None]) -> str:
    n = len(ranks)
    found = [sum(1 for r in ranks if r is not None and r <= c) for c in (1, 5, 10, 200)]
    mrr = sum(1 / r for r in ranks if r is not None and r <= 10) / n
    return (
        f"first {found[0]:4} top5 {found[1]:4} top10 {found[2]:4} top200 {found[3]:4} MRR {mrr:.3f}"
    )


show("\nrank fusion: 1/(60 + library rank) + weight/(60 + rank within the routed branches)")
base = [fused_rank(i, None, "", 0, 0.0, 60) for i in range(len(queries))]
show(f"  {'library only':44} {totals(base)}", flush=True)
for key in ("framework", "namespace", "subject"):
    for how, width in (("oracle", 0), ("votes", 1), ("votes", 3)):
        for weight in (0.5, 1.0):
            ranks = [fused_rank(i, key, how, width, weight, 60) for i in range(len(queries))]
            show(f"  {f'{key} {how} B={width} weight={weight}':44} {totals(ranks)}", flush=True)
show(f"\ndone in {time.perf_counter() - started:.1f}s")
