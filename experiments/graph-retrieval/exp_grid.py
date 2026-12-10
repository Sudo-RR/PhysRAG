"""Experiments C (combined), D and E on one set of per-query signals, then a grid of weights.

Signals, for each query, over the rows of its answer library:
  cos   cosine similarity (bge-small, fixed);
  G     graph score along TYPE references out of the first k hits (Experiment B/C's best
        relation), each seed weighted 1/rank, divided by the query's largest value;
  M     module routing (D, source-derived hierarchy): the seeds' 1/rank weights summed by
        module, then a row gets its module's share; the modules of G's neighbours add theirs;
  P     physics-conditioned (E), Mathlib queries only: the first k hits in each physics library,
        their references (any kind) into the Mathlib Physlib was built against, matched to the
        indexed Mathlib BY EXACT NAME (a labelled cross-revision heuristic);
  O     the global physics-usage overlay of Step 3 (the comparison), as the lookup adds it.
Candidates: the lookup's 200 plus the best `extra` rows by G and by P.
Ranking: cos + sum of weight * signal, then the lookup's namespace-first ordering.

usage: python -I exp_grid.py <store> <repo> <vectors> <graph dir> <overlay> <out json>
  [held-out] [grid json]
"""

from __future__ import annotations

import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import F_TAUCETI, TYPE, Setup, show

from physrag.dense.index import Hit
from physrag.lookup.engine import CANDIDATES, namespace_first
from physrag.lookup.overlay import load_overlay, overlay_prior

store, repo, vectors, graph_dir, overlay_path, out = (Path(a) for a in sys.argv[1:7])
held_out = len(sys.argv) > 7 and sys.argv[7] == "held-out"
GRID = json.loads(sys.argv[8]) if len(sys.argv) > 8 else None
K, EXTRA = 10, 200
st = Setup(store, repo, vectors, graph_dir, held_out=held_out)
g = st.g
tau = (g.flags & F_TAUCETI) > 0
prior = overlay_prior(load_overlay(overlay_path), st.lookup)
MATH = "mathlib"
physics = [lib for lib in st.lib_code if lib != MATH]
module = g.module


def out_edges(nodes: np.ndarray, mask: int) -> tuple[np.ndarray, np.ndarray]:
    starts, ends = g.out_indptr[nodes], g.out_indptr[nodes + 1]
    lengths = ends - starts
    total = int(lengths.sum())
    if total == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    owner = np.repeat(np.arange(len(nodes)), lengths)
    pos = np.arange(total) + np.repeat(starts - np.r_[0, np.cumsum(lengths)[:-1]], lengths)
    keep = (g.out_kinds[pos] & mask) > 0
    return owner[keep], g.out_indices[pos[keep]].astype(np.int64)


def to_rows(node_scores: dict[int, float], code: int) -> dict[int, float]:
    rows: dict[int, float] = {}
    for node, value in node_scores.items():
        for r in st.node_rows.get(node, ()):
            if st.row_lib[r] == code:
                rows[r] = max(rows.get(r, 0.0), value)
    top = max(rows.values(), default=0.0)
    return {r: v / top for r, v in rows.items()} if top > 0 else {}


def accumulate(owner: np.ndarray, nb: np.ndarray, w: np.ndarray) -> dict[int, float]:
    if not len(nb):
        return {}
    uniq, inv = np.unique(nb, return_inverse=True)
    sums = np.bincount(inv, weights=w[owner])
    return dict(zip(uniq.tolist(), sums.tolist(), strict=True))


queries = []
t = time.perf_counter()
for i, (file, known) in enumerate(st.queries):
    if not st.accepted[i]:
        continue
    lib = known.library
    code = st.lib_code[lib]
    base = st.ranked(i, lib)
    seeds = base[:K]
    nodes = st.row_node[seeds]
    ok = nodes >= 0
    w = (1.0 / np.arange(1, K + 1))[ok]
    nodes = nodes[ok]
    owner, nb = out_edges(nodes, TYPE)
    keep = ~tau[nb]
    owner, nb = owner[keep], nb[keep]
    G = to_rows(accumulate(owner, nb, w), code)
    # Module routing: the seeds' own modules, and the modules of what they refer to by type.
    mod_w: dict[int, float] = {}
    for node, weight in zip(nodes.tolist(), w.tolist(), strict=True):
        m = int(module[node])
        if m >= 0:
            mod_w[m] = mod_w.get(m, 0.0) + weight
    mod_g: dict[int, float] = {}
    for o, n in zip(owner.tolist(), nb.tolist(), strict=True):
        m = int(module[n])
        if m >= 0:
            mod_g[m] = mod_g.get(m, 0.0) + w[o]
    P: dict[int, float] = {}
    if lib == MATH:
        pnodes, pw = [], []
        for plib in physics:
            prow = st.ranked(i, plib, K)
            pn = st.row_node[prow]
            pk = pn >= 0
            pnodes.append(pn[pk])
            pw.append((1.0 / np.arange(1, len(prow) + 1))[pk])
        pnodes_a = np.concatenate(pnodes)
        pw_a = np.concatenate(pw)
        po, pnb = out_edges(pnodes_a, 7)
        mapped = st.heuristic_map[pnb]
        ok2 = mapped >= 0
        P = to_rows(accumulate(po[ok2], mapped[ok2], pw_a), code)
    base_set = set(base.tolist())
    extra = sorted((r for r in G if r not in base_set), key=lambda r: (-G[r], r))[:EXTRA]
    extra += sorted((r for r in P if r not in base_set and r not in G), key=lambda r: (-P[r], r))[
        :EXTRA
    ]
    cands = np.array(base.tolist() + extra, dtype=np.int64)
    cn = st.row_node[cands]
    mods = np.where(cn >= 0, module[np.maximum(cn, 0)], -1)
    top_m = max(mod_w.values(), default=1.0)
    top_mg = max(mod_g.values(), default=1.0)
    feats = {
        "cos": st.S[i][cands].astype(np.float64),
        "G": np.array([G.get(int(r), 0.0) for r in cands]),
        "M": np.array([mod_w.get(int(m), 0.0) / top_m for m in mods]),
        "MG": np.array([mod_g.get(int(m), 0.0) / top_mg for m in mods]),
        "P": np.array([P.get(int(r), 0.0) for r in cands]),
        "O": np.array([prior.get(int(r), 0.0) for r in cands]),
    }
    queries.append((i, file, lib, cands, feats, len(base)))
show(f"signals for {len(queries)} queries in {time.perf_counter() - t:.0f}s")


def run(weights: dict[str, float]) -> dict[int, int | None]:
    ranks: dict[int, int | None] = {}
    math_only = bool(weights.get("mathOnly"))
    for i, _file, lib, cands, f, nbase in queries:
        if math_only and lib != MATH:
            ranks[i] = base_ranks[i]
            continue
        use_extra = any(weights.get(s, 0) for s in ("G", "P"))
        n = len(cands) if use_extra else nbase
        score = f["cos"][:n].copy()
        for s, wt in weights.items():
            if wt and s != "mathOnly":
                score += wt * f[s][:n]
        order = np.lexsort((cands[:n], -score))
        hits = [Hit(int(cands[j]), float(score[j])) for j in order]
        final = [h.row for h in namespace_first(hits, st.names.__getitem__, len(hits))][:CANDIDATES]
        ranks[i] = st.first_accepted(i, final[:10])
    return ranks


def stats(ranks: dict[int, int | None], keep=lambda _: True) -> dict:
    sel = [q for q in queries if keep(q)]
    rr = np.array([1 / ranks[q[0]] if ranks[q[0]] else 0.0 for q in sel])
    return {
        "n": len(sel),
        "mrr": float(rr.mean()) if len(rr) else 0.0,
        "hit1": int(sum(ranks[q[0]] == 1 for q in sel)),
        "hit5": int(sum(bool(ranks[q[0]]) and ranks[q[0]] <= 5 for q in sel)),
        "hit10": int(sum(bool(ranks[q[0]]) for q in sel)),
    }


def delta(a: dict, b: dict, keep=lambda _: True) -> tuple[int, int]:
    up = down = 0
    for q in queries:
        if not keep(q):
            continue
        x = 1 / a[q[0]] if a[q[0]] else 0
        y = 1 / b[q[0]] if b[q[0]] else 0
        up += x > y
        down += x < y
    return up, down


is_math = lambda q: q[2] == MATH  # noqa: E731
not_math = lambda q: q[2] != MATH  # noqa: E731
base_ranks: dict[int, int | None] = {}
base = run({})
base_ranks.update(base)
show(
    f"baseline all {stats(base)} | Mathlib {stats(base, is_math)} | physics {stats(base, not_math)}"
)
grid = GRID or (
    [{"G": w} for w in (0.01, 0.02, 0.03, 0.04)]
    + [{"M": w} for w in (0.005, 0.01, 0.02)]
    + [{"MG": w} for w in (0.005, 0.01, 0.02)]
    + [{"P": w} for w in (0.005, 0.01, 0.02, 0.04)]
    + [{"O": 1.0}]
    + [{"G": a, "MG": b} for a, b in itertools.product((0.02, 0.03), (0.005, 0.01))]
    + [{"G": a, "P": b} for a, b in itertools.product((0.02, 0.03), (0.005, 0.01, 0.02))]
    + [{"G": a, "O": 1.0} for a in (0.02, 0.03)]
    + [{"G": a, "mathOnly": 1} for a in (0.02, 0.03, 0.04)]
)
results = [{"weights": {}, "ranks": base}]
for weights in grid:
    r = run(weights)
    results.append({"weights": weights, "ranks": r})
    up, down = delta(r, base)
    mu, md = delta(r, base, is_math)
    pu, pd = delta(r, base, not_math)
    show(
        f"{json.dumps(weights):34} all {stats(r)['mrr']:.4f} +{up} -{down} | Mathlib "
        f"{stats(r, is_math)['mrr']:.4f} "
        f"+{mu} -{md} | physics {stats(r, not_math)['mrr']:.4f} +{pu} -{pd}"
    )
out.write_text(
    json.dumps(
        {
            "heldOut": held_out,
            "queries": [{"i": i, "file": file, "library": lib} for i, file, lib, *_ in queries],
            "results": [
                {"weights": x["weights"], "ranks": {str(k): v for k, v in x["ranks"].items()}}
                for x in results
            ],
        }
    ),
    encoding="utf-8",
)
show(f"done in {time.perf_counter() - t:.0f}s")
