"""Step 2: a linear framework router for each library, trained on the index's own rows:
its routing recall, and rank fusion with it, on the tuning queries.

usage: python -I linear.py <index store> <cache dir> <repo root>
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


# A linear router for each library: softmax regression from a declaration's vector to its
# framework, trained on the index's own rows (no query is used), then applied to queries.
SCALE = 20.0


def train_router(library: str, key: str, l2: float, epochs: int = 12, batch: int = 4096):
    level = levels[key]
    rows_ = np.flatnonzero(lib_code == branches.tables[LIBRARY][library])
    classes = np.unique(branches.codes[level][rows_])
    position = {int(c): j for j, c in enumerate(classes)}
    y = np.array([position[int(c)] for c in branches.codes[level][rows_]])
    X = V[rows_]
    W = np.zeros((X.shape[1], len(classes)), np.float32)
    b = np.zeros(len(classes), np.float32)
    moments = [np.zeros_like(W), np.zeros_like(W), np.zeros_like(b), np.zeros_like(b)]
    rng = np.random.default_rng(0)
    step, lr, beta1, beta2 = 0, 0.01, 0.9, 0.999
    for _ in range(epochs):
        perm = rng.permutation(len(rows_))
        for start in range(0, len(rows_), batch):
            idx = perm[start : start + batch]
            xb = X[idx] * SCALE
            logits = xb @ W + b
            logits -= logits.max(axis=1, keepdims=True)
            p = np.exp(logits)
            p /= p.sum(axis=1, keepdims=True)
            p[np.arange(len(idx)), y[idx]] -= 1.0
            grads = (xb.T @ p / len(idx) + l2 * W, p.mean(axis=0))
            step += 1
            for param, grad, m, v in (
                (W, grads[0], moments[0], moments[1]),
                (b, grads[1], moments[2], moments[3]),
            ):
                m *= beta1
                m += (1 - beta1) * grad
                v *= beta2
                v += (1 - beta2) * grad * grad
                param -= lr * (m / (1 - beta1**step)) / (np.sqrt(v / (1 - beta2**step)) + 1e-8)
    return classes, W, b


def router_probabilities(router, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    classes, W, b = router
    logits = (q * SCALE) @ W + b
    logits -= logits.max()
    p = np.exp(logits)
    p /= p.sum()
    order_ = np.argsort(-p, kind="stable")
    return classes[order_], p[order_]


def gated_rank(i: int, routed: list[int], weight: float = 1.0, k: int = 60) -> int | None:
    if not accepted[i]:
        return None
    known = queries[i][1]
    lib_rows = np.flatnonzero(lib_code == branches.tables[LIBRARY][known.library])
    first = boosted(lib_rows, S[i][lib_rows])
    fused: dict[int, float] = {row: 1 / (k + r) for r, row in enumerate(first, start=1)}
    if routed:
        members = np.concatenate([rows_of["framework"][c] for c in routed])
        for r, row in enumerate(boosted(members, S[i][members]), start=1):
            fused[row] = fused.get(row, 0.0) + weight / (k + r)
    ranked = sorted(fused, key=lambda row: (-fused[row], row))[:CANDIDATES]
    for position_, row in enumerate(ranked, start=1):
        if row in accepted[i]:
            return position_
    return None


library_ids = sorted({known.library for _, known in queries})
for l2 in (1e-4, 1e-3):
    started = time.perf_counter()
    routers = {lib: train_router(lib, "framework", l2) for lib in library_ids}
    show(
        f"\nlinear framework router, l2={l2}, trained in {time.perf_counter() - started:.0f}s",
        flush=True,
    )
    best: list[tuple[np.ndarray, np.ndarray]] = []
    hits = dict.fromkeys((1, 3, 5, 10, 20), 0)
    for i, (_, known) in enumerate(queries):
        classes, p = router_probabilities(routers[known.library], Q[i])
        best.append((classes, p))
        if not accepted[i]:
            continue
        wanted = {int(branches.codes[FRAMEWORK][r]) for r in accepted[i]}
        pos = next((j for j, c in enumerate(classes, start=1) if int(c) in wanted), None)
        for B in hits:
            hits[B] += pos is not None and pos <= B
    show(
        "  routing recall " + "  ".join(f"@{B}:{hits[B] / len(queries):.3f}" for B in hits),
        flush=True,
    )
    for tau in (0.0, 0.3, 0.5, 0.7, 0.9):
        routed_count = 0
        right = 0
        ranks = []
        for i in range(len(queries)):
            classes, p = best[i]
            routed = [int(classes[0])] if p[0] >= tau else []
            routed_count += bool(routed)
            if routed and accepted[i]:
                right += routed[0] in {int(branches.codes[FRAMEWORK][r]) for r in accepted[i]}
            ranks.append(gated_rank(i, routed))
        show(
            f"  route if p >= {tau}: {routed_count:4} routed, {right:4} right   {totals(ranks)}",
            flush=True,
        )
show("\ndone")
