"""Experiments B and C, on the tuning queries: add graph neighbours of the lookup's first k
hits to its 200 candidates, and rank all of them by cosine plus a bounded graph score.

Cosine alone can never lift an added candidate above the 200 the lookup already has, so the
two experiments are one: candidates come from the graph, and only a graph score can rank them.

graph score g(v) = sum over seeds s adjacent to v of w(s) * norm(s, v), divided by its largest
value in the query, so g is in [0, 1]. final score = cosine + weight * g, then the lookup's own
namespace-first ordering over the merged candidates.

usage: python -I exp_bc.py <index store> <repo root> <vectors> <graph dir> <out json> [held-out]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import F_TAUCETI, PROOF, TYPE, VALUE, Setup, show

from physrag.dense.index import Hit
from physrag.lookup.engine import CANDIDATES, namespace_first

store, repo, vectors, graph_dir, out = (Path(a) for a in sys.argv[1:6])
held_out = len(sys.argv) > 6 and sys.argv[6] == "held-out"
CONFIGS = json.loads(sys.argv[7]) if len(sys.argv) > 7 else None
st = Setup(store, repo, vectors, graph_dir, held_out=held_out)
g = st.g
tau = (g.flags & F_TAUCETI) > 0
deg = {
    "out": np.diff(g.out_indptr).astype(np.float64),
    "in": np.diff(g.in_indptr).astype(np.float64),
}
hidden = ~st.node_is_row  # nodes no row stands for: private, generated, unindexed

RELATIONS = {
    "type out": [(TYPE, "out")],
    "type in": [(TYPE, "in")],
    "proof out": [(PROOF, "out")],
    "proof in": [(PROOF, "in")],
    "value out": [(VALUE, "out")],
    "value in": [(VALUE, "in")],
    "all out": [(7, "out")],
    "all in": [(7, "in")],
    "type both": [(TYPE, "out"), (TYPE, "in")],
    "all both": [(7, "out"), (7, "in")],
}
OTHER = {"out": "in", "in": "out"}


def edge_lists(seed_nodes: np.ndarray, mask: int, direction: str) -> tuple[np.ndarray, np.ndarray]:
    """(seed position, neighbour) pairs, one per edge."""
    if direction == "out":
        indptr, indices, kinds = g.out_indptr, g.out_indices, g.out_kinds
    else:
        indptr, indices, kinds = g.in_indptr, g.in_indices, g.in_kinds
    starts, ends = indptr[seed_nodes], indptr[seed_nodes + 1]
    lengths = ends - starts
    total = int(lengths.sum())
    if total == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    owner = np.repeat(np.arange(len(seed_nodes)), lengths)
    pos = np.arange(total) + np.repeat(starts - np.r_[0, np.cumsum(lengths)[:-1]], lengths)
    keep = (kinds[pos] & mask) > 0
    return owner[keep], indices[pos[keep]].astype(np.int64)


def graph_scores(
    seed_nodes: np.ndarray, weights: np.ndarray, relation, norm: str, via_hidden: bool
) -> dict[int, float]:
    """Node -> graph score, over nodes rows stand for."""
    acc: dict[int, float] = {}
    for mask, direction in relation:
        owner, nb = edge_lists(seed_nodes, mask, direction)
        if via_hidden and len(nb):
            # One more step, in the same direction, through nodes no row stands for.
            h = hidden[nb] & ~tau[nb]
            o2, n2 = edge_lists(nb[h], mask, direction)
            owner = np.concatenate([owner, owner[h][o2]])
            nb = np.concatenate([nb, n2])
        keep = st.node_is_row[nb] & ~tau[nb]
        owner, nb = owner[keep], nb[keep]
        if not len(nb):
            continue
        w = weights[owner]
        if norm == "sym":
            w = w / np.sqrt(deg[direction][seed_nodes[owner]] * deg[OTHER[direction]][nb])
        elif norm == "seed":
            w = w / deg[direction][seed_nodes[owner]]
        uniq, inv = np.unique(nb, return_inverse=True)
        sums = np.bincount(inv, weights=w)
        for node, value in zip(uniq.tolist(), sums.tolist(), strict=True):
            acc[node] = acc.get(node, 0.0) + value
    return acc


MATH = "mathlib"


def evaluate(
    k: int, rel_name: str, norm: str, via_hidden: bool, weights_: list[float], extra: int
) -> list[dict]:
    rel = RELATIONS[rel_name]
    ranks = {w: [] for w in weights_}
    recall = {w: [] for w in weights_}
    for i, (_, known) in enumerate(st.queries):
        if not st.accepted[i]:
            continue
        lib = known.library
        code = st.lib_code[lib]
        base = st.ranked(i, lib)  # 200 rows, namespace-first order
        cos = st.S[i]
        seed_rows = base[:k]
        seed_nodes = st.row_node[seed_rows]
        ok = seed_nodes >= 0
        seed_nodes = seed_nodes[ok]
        w_seed = 1.0 / np.arange(1, k + 1)[ok]
        gs = graph_scores(seed_nodes, w_seed, rel, norm, via_hidden) if len(seed_nodes) else {}
        # Scores per row of this library.
        row_g: dict[int, float] = {}
        for node, value in gs.items():
            for r in st.node_rows[node]:
                if st.row_lib[r] == code:
                    row_g[r] = max(row_g.get(r, 0.0), value)
        top_g = max(row_g.values(), default=0.0)
        base_set = set(base.tolist())
        added = sorted((r for r in row_g if r not in base_set), key=lambda r: (-row_g[r], r))[
            :extra
        ]
        cands = base.tolist() + added
        for wgt in weights_:
            scores = [
                cos[r] + (wgt * row_g.get(r, 0.0) / top_g if top_g > 0 else 0.0) for r in cands
            ]
            order = sorted(range(len(cands)), key=lambda j: (-scores[j], cands[j]))
            hits = [Hit(cands[j], float(scores[j])) for j in order]
            final = [h.row for h in namespace_first(hits, st.names.__getitem__, len(hits))][
                :CANDIDATES
            ]
            ranks[wgt].append((i, st.first_accepted(i, final[:10]), lib == MATH))
            recall[wgt].append(bool(st.accepted[i] & set(cands)))
    results = []
    for wgt in weights_:
        rs = ranks[wgt]
        results.append(
            {
                "k": k,
                "relation": rel_name,
                "norm": norm,
                "viaHidden": via_hidden,
                "weight": wgt,
                "extra": extra,
                "ranks": {str(i): r for i, r, _ in rs},
                "candidateRecall": sum(recall[wgt]) / len(recall[wgt]),
            }
        )
    return results


def summary(ranks: dict, base_ranks: dict | None = None) -> str:
    rr = [1 / r if r else 0.0 for r in ranks.values()]
    h1 = sum(1 for r in ranks.values() if r == 1)
    h10 = sum(1 for r in ranks.values() if r)
    text = f"MRR@10 {np.mean(rr):.4f} Hit@1 {h1} Hit@10 {h10}"
    if base_ranks is not None:
        better = worse = 0
        for q, r in ranks.items():
            b = base_ranks[q]
            a1, b1 = (1 / r if r else 0), (1 / b if b else 0)
            better += a1 > b1
            worse += a1 < b1
        text += f" +{better} -{worse}"
    return text


t = time.perf_counter()
results = []
baseline = evaluate(10, "all out", "none", False, [0.0], 0)[0]
base_ranks = baseline["ranks"]
math_q = {str(i) for i, (_, k) in enumerate(st.queries) if k.library == MATH and st.accepted[i]}
show(
    f"baseline {summary(base_ranks)}; Mathlib "
    f"{summary({q: r for q, r in base_ranks.items() if q in math_q})}"
    f"; candidate recall {baseline['candidateRecall']:.4f}"
)
results.append(baseline)
WEIGHTS = [0.005, 0.01, 0.02, 0.04]
configs = CONFIGS or [
    {"k": k, "relation": rel, "norm": norm, "viaHidden": vh, "extra": 200}
    for k in (10, 30)
    for rel in RELATIONS
    for norm in ("none", "sym")
    for vh in (False,)
] + [
    {"k": 10, "relation": rel, "norm": "sym", "viaHidden": True, "extra": 200}
    for rel in ("all out", "all both", "proof out", "type both")
]
for c in configs:
    rs = evaluate(
        c["k"], c["relation"], c["norm"], c["viaHidden"], c.get("weights", WEIGHTS), c["extra"]
    )
    for r in rs:
        results.append(r)
        m = {q: v for q, v in r["ranks"].items() if q in math_q}
        mb = {q: v for q, v in base_ranks.items() if q in math_q}
        show(
            f"k={r['k']:2} {r['relation']:10} norm {r['norm']:4} hidden {int(r['viaHidden'])} w "
            f"{r['weight']:.3f}: "
            f"{summary(r['ranks'], base_ranks)} | Mathlib {summary(m, mb)} | recall "
            f"{r['candidateRecall']:.4f}"
        )
show(f"done in {time.perf_counter() - t:.0f}s")
out.write_text(json.dumps({"heldOut": held_out, "results": results}), encoding="utf-8")
