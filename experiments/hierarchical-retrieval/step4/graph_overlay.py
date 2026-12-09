"""Step 4: cross-library expansion on top of the Step 3 overlay, on the Mathlib
tuning queries.

usage: python -I graph_overlay.py <index store> <cache dir> <repo root> <native.jsonl>
    <overlay.json>
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from physrag.dense.commands import index_model, query_embedder
from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import CANDIDATES, Lookup, namespace_first
from physrag.lookup.hierarchy import LIBRARY, NAMESPACE, label_rows
from physrag.lookup.oracle import Branches, libraries_of_rows, similarities
from physrag.lookup.order import load_order
from physrag.lookup.overlay import lift, load_overlay
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


store, cache, repo, native = (Path(arg) for arg in sys.argv[1:5])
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


# ---- The graph: every reference of a Physlib, PhyslibAlpha or QuantumInfo declaration to a
# declaration the index serves, by type or by value. Untrusted data: parsed, never run.

ROOTS = ("Physlib", "PhyslibAlpha", "QuantumInfo")
row_of: dict[str, int] = {}
for row, name in enumerate(names):
    if libraries[row]:
        row_of.setdefault(name, row)
edges: dict[str, list[tuple[int, int]]] = {"type": [], "value": []}
unjoined_sources = 0
with native.open(encoding="utf-8") as handle:
    for raw in handle:
        record = json.loads(raw)
        source = row_of.get(record["id"])
        if source is None:
            unjoined_sources += 1
            continue
        for kind in ("type", "value"):
            for ref in record[f"{kind}References"]:
                target = row_of.get(ref["id"])
                if target is not None and target != source:
                    edges[kind].append((source, target))
for kind in edges:
    edges[kind] = sorted(set(edges[kind]))
lib_of_row = np.array([branches.tables[LIBRARY].get(lib, -1) if lib else -1 for lib in libraries])
code_name = {code: lib for lib, code in branches.tables[LIBRARY].items()}
show()
show(f"graph: {unjoined_sources} referring declarations not in the index")
for kind, pairs in edges.items():
    kinds = Counter((code_name[lib_of_row[s]], code_name[lib_of_row[t]]) for s, t in pairs)
    show(f"  {kind} edges joined: {len(pairs)}; by library pair: {dict(kinds)}")

N = len(rows)


def adjacency(pairs: list[tuple[int, int]], reverse: bool) -> list[np.ndarray]:
    lists: list[list[int]] = [[] for _ in range(N)]
    for s, t in pairs:
        if reverse:
            lists[t].append(s)
        else:
            lists[s].append(t)
    return [np.array(sorted(set(x)), dtype=np.int64) for x in lists]


both = edges["type"] + edges["value"]
uses = adjacency(both, reverse=False)  # what a declaration refers to
used_by = adjacency(both, reverse=True)  # what refers to it
in_degree = np.array([len(x) for x in used_by])
out_degree = np.array([len(x) for x in uses])


def top_rows(i: int, library: str, k: int) -> np.ndarray:
    """The lookup's first k rows for query i in a library, in its order."""
    code = branches.tables[LIBRARY][library]
    lib_rows = np.flatnonzero(lib_code == code)
    return np.array(boosted(lib_rows, S[i][lib_rows])[:k], dtype=np.int64)


def boosted(rows_: np.ndarray, scores: np.ndarray) -> list[int]:
    k = min(CANDIDATES, len(rows_))
    top = np.argpartition(-scores, k - 1)[:k]
    order_ = top[np.lexsort((rows_[top], -scores[top]))]
    hits = [Hit(int(rows_[j]), float(scores[j])) for j in order_]
    return [hit.row for hit in namespace_first(hits, names.__getitem__, CANDIDATES)]


def neighbours(seeds: np.ndarray, library_code: int, directions: str) -> set[int]:
    found: set[int] = set()
    for u in seeds:
        if "out" in directions:
            found.update(int(v) for v in uses[u] if lib_of_row[v] == library_code)
        if "in" in directions:
            found.update(int(v) for v in used_by[u] if lib_of_row[v] == library_code)
    return found


def first_accepted(i: int, ranked) -> int | None:
    for position, row in enumerate(ranked, start=1):
        if row in accepted[i]:
            return position
    return None


# ---- Headroom: answers the lookup misses (not among its 200 candidates) that one hop from
# its first k hits reaches. Same library for every query; for Mathlib queries also from the
# first k hits in Physlib and Physlib Alpha, along their references into Mathlib.
MATHLIB = "mathlib"
math_code = branches.tables[LIBRARY][MATHLIB]
physics = [lib.id for lib in order.libraries if lib.id != MATHLIB]
answerable = [i for i in range(len(queries)) if accepted[i]]
base_rank = {}
for i in answerable:
    base_rank[i] = first_accepted(i, top_rows(i, queries[i][1].library, CANDIDATES))
misses = [i for i in answerable if base_rank[i] is None]
show()
show(f"tuning queries with an answer: {len(answerable)}; missed by the lookup's 200: {len(misses)}")
for library_kind in ("mathlib", "physics"):
    group = [i for i in misses if (queries[i][1].library == MATHLIB) == (library_kind == "mathlib")]
    show(f"  {library_kind} misses: {len(group)}")
    for k in (10, 50, 200):
        same = cross = 0
        for i in group:
            library = queries[i][1].library
            code = branches.tables[LIBRARY][library]
            near = neighbours(top_rows(i, library, k), code, "out,in")
            same += bool(near & accepted[i])
            if library == MATHLIB:
                seeds = np.concatenate([top_rows(i, lib, k) for lib in physics])
                cross += bool(neighbours(seeds, math_code, "out") & accepted[i])
        show(
            f"    one hop from the first {k:3}: same library {same:3}, from physics hits {cross:3}"
        )


# ---- Bounded expansion. Seeds are the lookup's first k hits: in the query's own library
# (neighbours both ways, in that library), and for a Mathlib query also in Physlib and Physlib
# Alpha (their references into Mathlib). Each neighbour joins the candidates, and gains
# beta / ln(e + in-degree), so that constants referred to everywhere gain little.

damp = 1.0 / np.log(np.e + in_degree)


def expanded_rank(i: int, k: int, beta: float, cross: bool, same: bool) -> int | None:
    library = queries[i][1].library
    code = branches.tables[LIBRARY][library]
    lib_rows = np.flatnonzero(lib_code == code)
    scores = S[i][lib_rows]
    top = np.argpartition(-scores, CANDIDATES - 1)[:CANDIDATES]
    base = lib_rows[top]
    near: set[int] = set()
    if same:
        near |= neighbours(top_rows(i, library, k), code, "out,in")
    if cross and library == MATHLIB:
        seeds = np.concatenate([top_rows(i, lib, k) for lib in physics])
        near |= neighbours(seeds, math_code, "out")
    pool = np.unique(np.concatenate([base, np.array(sorted(near), dtype=np.int64)]))
    hits = sorted((Hit(int(r), float(S[i][r])) for r in pool), key=lambda h: (-h.score, h.row))
    prior = {r: beta * float(damp[r]) for r in near}
    ranked = [f.row for f in namespace_first(hits, names.__getitem__, CANDIDATES, prior)]
    return first_accepted(i, ranked)


def rr(rank):
    return 0.0 if rank is None or rank > 10 else 1 / rank


def line(ranks: dict[int, int | None], group: list[int]) -> str:
    n = len(group)
    found = [
        sum(1 for i in group if ranks[i] is not None and ranks[i] <= c) for c in (1, 5, 10, 200)
    ]
    mrr = sum(rr(ranks[i]) for i in group) / n
    return (
        f"first {found[0]:4} top5 {found[1]:4} top10 {found[2]:4} top200 {found[3]:4} MRR {mrr:.3f}"
    )


maths = [i for i in answerable if queries[i][1].library == MATHLIB]
others = [i for i in answerable if queries[i][1].library != MATHLIB]
base_full = {i: expanded_rank(i, 10, 0.0, False, False) for i in answerable}
# assert all(base_full[i] == base_rank[i] for i in answerable), "the baseline must match the lookup"


# ---- With the Step 3 overlay: does cross-library expansion add to the overlay's prior?

overlay = load_overlay(Path(sys.argv[5]))
overlay_lift = np.zeros(N, np.float32)
for r in np.flatnonzero(lib_code == math_code):
    uses_ = overlay.declarations.get(names[r])
    if uses_ is not None:
        overlay_lift[r] = lift(uses_.total)


def combined_rank(i: int, k: int, beta: float) -> int | None:
    library = queries[i][1].library
    code = branches.tables[LIBRARY][library]
    lib_rows = np.flatnonzero(lib_code == code)
    scores = S[i][lib_rows]
    top = np.argpartition(-scores, CANDIDATES - 1)[:CANDIDATES]
    base = lib_rows[top]
    near: set[int] = set()
    if beta and library == MATHLIB:
        seeds = np.concatenate([top_rows(i, lib, k) for lib in physics])
        near = neighbours(seeds, math_code, "out")
    pool = np.unique(np.concatenate([base, np.array(sorted(near), dtype=np.int64)]))
    hits = sorted((Hit(int(r), float(S[i][r])) for r in pool), key=lambda h: (-h.score, h.row))
    prior = {int(r): float(overlay_lift[r]) for r in pool if overlay_lift[r]}
    for r in near:
        prior[r] = prior.get(r, 0.0) + beta * float(damp[r])
    ranked = [f.row for f in namespace_first(hits, names.__getitem__, CANDIDATES, prior)]
    return first_accepted(i, ranked)


show()
show("with the overlay (tuning, Mathlib queries)")
with_overlay = {i: combined_rank(i, 10, 0.0) for i in maths}
show(f"  {'overlay alone':40} {line(with_overlay, maths)}")
for k in (10, 50):
    for beta in (0.01, 0.02):
        ranks = {i: combined_rank(i, k, beta) for i in maths}
        wins = sum(1 for i in maths if rr(ranks[i]) > rr(with_overlay[i]))
        losses = sum(1 for i in maths if rr(ranks[i]) < rr(with_overlay[i]))
        show(
            f"  {f'overlay + cross-library, k {k}, beta {beta}':40} {line(ranks, maths)}   "
            f"against the overlay alone: {wins} wins, {losses} losses",
            flush=True,
        )
