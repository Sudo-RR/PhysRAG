"""Experiment A: how many answers the lookup misses could the graph reach at all, on the
tuning queries. Reachability, not retrieval: a reached answer still has to be ranked.

usage: python -I exp_a.py <index store> <repo root> <tuning vectors> <graph dir> <out json>
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import F_TAUCETI, PROOF, TYPE, VALUE, Setup, neighbours, show

store, repo, vectors, graph_dir, out = (Path(a) for a in sys.argv[1:6])
st = Setup(store, repo, vectors, graph_dir, held_out=False)
g = st.g
tau = (g.flags & F_TAUCETI) > 0
deg_out = np.diff(g.out_indptr)
deg_in = np.diff(g.in_indptr)
MATH = "mathlib"
physics = [lib for lib in st.lib_code if lib != MATH]

answerable = [i for i in range(len(st.queries)) if st.accepted[i]]
base = {i: st.first_accepted(i, st.ranked(i, st.queries[i][1].library)) for i in answerable}
misses = [i for i in answerable if base[i] is None]
answer_nodes = {
    i: {int(st.row_node[r]) for r in st.accepted[i] if st.row_node[r] >= 0} for i in misses
}
no_node = [i for i in misses if not answer_nodes[i]]
show(
    f"tuning queries with an answer: {len(answerable)}; missed among 200: {len(misses)} "
    f"(Mathlib {sum(st.queries[i][1].library == MATH for i in misses)}); misses whose answer has "
    f"no graph node: {len(no_node)}"
)

RELATIONS = {
    "type out": [(TYPE, "out")],
    "type in": [(TYPE, "in")],
    "proof out": [(PROOF, "out")],
    "proof in": [(PROOF, "in")],
    "value out": [(VALUE, "out")],
    "value in": [(VALUE, "in")],
    "type both": [(TYPE, "out"), (TYPE, "in")],
    "proof both": [(PROOF, "out"), (PROOF, "in")],
    "all out": [(7, "out")],
    "all in": [(7, "in")],
    "all both": [(7, "out"), (7, "in")],
}


def expand(seeds: np.ndarray, rel, depth: int, through: str, cap: int | None) -> np.ndarray:
    """Nodes reached from seeds in 1..depth steps. through: 'any' lets any non-Tau-Ceti node be
    an intermediate; 'rows' continues only from nodes that are index rows. cap: do not expand
    from a node whose degree in that direction exceeds it."""
    reached = np.zeros(g.n, dtype=bool)
    frontier = seeds[~tau[seeds]]
    for step in range(depth):
        found = []
        for mask, direction in rel:
            src = frontier
            if cap is not None:
                d = deg_out if direction == "out" else deg_in
                src = src[d[src] <= cap]
            found.append(neighbours(g, src, mask, direction))
        nxt = np.unique(np.concatenate(found)) if found else np.empty(0, dtype=np.int64)
        nxt = nxt[~tau[nxt] & ~reached[nxt]]
        reached[nxt] = True
        if step + 1 < depth:
            frontier = nxt if through == "any" else nxt[st.node_is_row[nxt]]
    return np.flatnonzero(reached)


def measure(seed_k: int, rel_name: str, depth: int, through: str, cap: int | None) -> dict:
    rel = RELATIONS[rel_name]
    hit = {"mathlib": 0, "physics": 0}
    added = []
    for i in misses:
        lib = st.queries[i][1].library
        code = st.lib_code[lib]
        seed_rows = st.ranked(i, lib, seed_k)
        seeds = np.unique(st.row_node[seed_rows][st.row_node[seed_rows] >= 0])
        reached = expand(seeds, rel, depth, through, cap)
        cand = reached[st.node_is_row[reached] & (st.node_lib[reached] == code)]
        added.append(len(cand))
        if answer_nodes[i] & set(cand.tolist()):
            hit["mathlib" if lib == MATH else "physics"] += 1
    a = np.array(added)
    return {
        "seedK": seed_k,
        "relation": rel_name,
        "depth": depth,
        "through": through,
        "cap": cap,
        "recovered": hit,
        "recoveredTotal": sum(hit.values()),
        "addedCandidates": {
            "median": float(np.median(a)),
            "p90": float(np.percentile(a, 90)),
            "max": int(a.max()),
        },
    }


def cross(seed_k: int, mask: int) -> dict:
    """Mathlib misses: from the physics libraries' first k hits, out along Physlib's references into
    its own Mathlib (fc4f59e), then by exact name to the indexed Mathlib. A labelled heuristic."""
    hit = 0
    added = []
    for i in misses:
        if st.queries[i][1].library != MATH:
            continue
        rows_ = np.concatenate([st.ranked(i, lib, seed_k) for lib in physics])
        seeds = np.unique(st.row_node[rows_][st.row_node[rows_] >= 0])
        seeds = seeds[~tau[seeds]]
        ext = np.unique(neighbours(g, seeds, mask, "out"))
        mapped = st.heuristic_map[ext]
        mapped = np.unique(mapped[mapped >= 0])
        cand = mapped[st.node_is_row[mapped]]
        added.append(len(cand))
        hit += bool(answer_nodes[i] & set(cand.tolist()))
    a = np.array(added)
    return {
        "seedK": seed_k,
        "relation": f"physics->mathlib heuristic mask {mask}",
        "depth": 1,
        "recoveredMathlib": hit,
        "addedCandidates": {
            "median": float(np.median(a)),
            "p90": float(np.percentile(a, 90)),
            "max": int(a.max()),
        },
    }


results = []
t = time.perf_counter()
for k in (10, 50, 200):
    for rel_name in RELATIONS:
        r = measure(k, rel_name, 1, "any", None)
        results.append(r)
        show(
            f"k={k:3} depth 1 {rel_name:10} recovered {r['recoveredTotal']:3} {r['recovered']} "
            f"added {r['addedCandidates']}"
        )
for k in (10, 50):
    for rel_name in ("type both", "proof both", "all both", "type out", "type in"):
        for through in ("rows", "any"):
            for cap in (None, 200):
                r = measure(k, rel_name, 2, through, cap)
                results.append(r)
                show(
                    f"k={k:3} depth 2 {rel_name:10} via {through:4} cap {cap} recovered "
                    f"{r['recoveredTotal']:3} {r['recovered']} added {r['addedCandidates']}"
                )
for k in (10, 50, 200):
    for mask in (TYPE, PROOF, 7):
        r = cross(k, mask)
        results.append(r)
        show(
            f"k={k:3} cross {r['relation']:40} recovered {r['recoveredMathlib']} added "
            f"{r['addedCandidates']}"
        )
show(f"done in {time.perf_counter() - t:.0f}s")
out.write_text(
    json.dumps(
        {
            "misses": len(misses),
            "missesWithoutNode": len(no_node),
            "mathlibMisses": sum(st.queries[i][1].library == MATH for i in misses),
            "results": results,
        },
        indent=1,
    ),
    encoding="utf-8",
)
