"""Step 2: prototype routing on the tuning queries. How often each level's prototypes
rank the answer's branch high, and the prototype prior end to end.

usage: python -I routing.py <index store> <cache dir> <repo root>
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

# 1. Routing recall within the answer's library.
show("\nrouting recall within the answer's library (answer's branch among the top B by prototype)")
route_rank = {}
for key, level in levels.items():
    ranks = []
    for i, (_, known) in enumerate(queries):
        if not accepted[i]:
            ranks.append(None)
            continue
        candidates = library_branches[key, known.library]
        sims = protos[key][candidates] @ Q[i]
        order_ = candidates[np.argsort(-sims, kind="stable")]
        wanted = {int(branches.codes[level][r]) for r in accepted[i]}
        position = next(p for p, c in enumerate(order_, start=1) if int(c) in wanted)
        ranks.append(position)
    route_rank[key] = ranks
    have = [r for r in ranks if r is not None]
    sizes = [len(library_branches[key, k.library]) for _, k in queries]
    show(
        f"  {key:10} branches/library median {int(np.median(sizes)):5}  "
        + "  ".join(
            f"@{b}:{sum(r <= b for r in have) / len(ranks):.3f}" for b in (1, 3, 5, 10, 20, 50)
        )
    )


# 2. End to end within the answer's library: cosine + w * cosine to the row's branch prototype.
def rank_of(i: int, weights: dict[str, float], pool: int, routed: int) -> int | None:
    known = queries[i][1]
    if not accepted[i]:
        return None
    scores = S[i]
    mask = lib_code == branches.tables[LIBRARY][known.library]
    lib_rows = np.flatnonzero(mask)
    lib_scores = scores[lib_rows]
    k = min(pool, len(lib_rows))
    top = lib_rows[np.argpartition(-lib_scores, k - 1)[:k]]
    candidates = set(top.tolist())
    for key, weight in weights.items():
        if routed and weight:
            library_codes = library_branches[key, known.library]
            sims = protos[key][library_codes] @ Q[i]
            for code in library_codes[np.argsort(-sims, kind="stable")[:routed]]:
                members = rows_of[key][int(code)]
                if len(members) > CANDIDATES:
                    members = members[
                        np.argpartition(-scores[members], CANDIDATES - 1)[:CANDIDATES]
                    ]
                candidates.update(members.tolist())
    cand = np.fromiter(candidates, dtype=np.intp)
    total = scores[cand].astype(np.float64)
    for key, weight in weights.items():
        if weight:
            codes = branches.codes[levels[key]][cand]
            total = total + weight * (protos[key][codes] @ Q[i])
    order_ = np.lexsort((cand, -total))[:CANDIDATES]
    hits = [Hit(int(cand[j]), float(total[j])) for j in order_]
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


show("\nend to end within the answer's library (namespace boost after)")
baseline = [rank_of(i, {}, CANDIDATES, 0) for i in range(len(queries))]
show(f"  {'cosine only, pool 200':40} {totals(baseline)}")
results = {}
for pool, routed in ((1000, 0), (1000, 5)):
    for key in ("subject", "framework", "namespace"):
        for weight in (0.05, 0.1, 0.2, 0.3, 0.5):
            ranks = [rank_of(i, {key: weight}, pool, routed) for i in range(len(queries))]
            results[pool, routed, key, weight] = ranks
            show(
                f"  {f'{key} w={weight} pool={pool} routed={routed}':40} {totals(ranks)}",
                flush=True,
            )
np.save(cache.parent / "hier" / "baseline-ranks.npy", np.array([r or 0 for r in baseline]))
show(f"\ndone in {time.perf_counter() - started:.1f}s")
