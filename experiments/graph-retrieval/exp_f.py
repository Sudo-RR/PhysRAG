"""Experiment F: structured context. At the same budget of declarations shown, does a short
list plus small graph groups around its first hits contain the answer more often than a plain
list, and at what size?

Budget N = 10 declarations of the answer's library:
  plain     the lookup's first 10;
  graph     the first 10 after the graph re-ranking chosen on the tuning queries (weight W);
  grouped-in  as grouped, but the theorems that name a hit in their statement (TYPE in).
  grouped   the first 4, then for each of the first 3: up to 2 declarations it refers to by
            type that define something (def, abbrev, structure, class, inductive) and are not
            already shown, best cosine first; any space left is filled from the plain list.
            A group's own imports are its members' modules.
Coverage: an accepted answer is among the N. Size: the lookup's text form for the N, in bytes.

usage: python -I exp_f.py <store> <repo> <vectors> <graph dir> <out json> [held-out]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import TYPE, Setup, show

from physrag.benchmark.common import clean
from physrag.dense.index import Hit
from physrag.lookup.engine import CANDIDATES, namespace_first

store, repo, vectors, graph_dir, out = (Path(a) for a in sys.argv[1:6])
held_out = len(sys.argv) > 6 and sys.argv[6] == "held-out"
W, N, HEAD, GROUPED, PER = 0.02, 10, 4, 3, 2
DEFINING = {"def", "abbrev", "structure", "class", "inductive", "class inductive"}
st = Setup(store, repo, vectors, graph_dir, held_out=held_out)
g = st.g


def type_out(node: int) -> np.ndarray:
    s, e = g.out_indptr[node], g.out_indptr[node + 1]
    nb = g.out_indices[s:e][(g.out_kinds[s:e] & TYPE) > 0]
    return nb.astype(np.int64)


def type_in(node: int) -> np.ndarray:
    s, e = g.in_indptr[node], g.in_indptr[node + 1]
    nb = g.in_indices[s:e][(g.in_kinds[s:e] & TYPE) > 0]
    return nb.astype(np.int64)


def graph_ranked(i: int, lib: str) -> list[int]:
    code = st.lib_code[lib]
    base = st.ranked(i, lib)
    rows: dict[int, float] = {}
    for rank, row in enumerate(base[:10], start=1):
        node = int(st.row_node[row])
        if node < 0:
            continue
        for nb in type_out(node).tolist():
            for r in st.node_rows.get(nb, ()):
                if st.row_lib[r] == code:
                    rows[r] = rows.get(r, 0.0) + 1.0 / rank
    top = max(rows.values(), default=0.0)
    base_set = set(base.tolist())
    extra = sorted((r for r in rows if r not in base_set), key=lambda r: (-rows[r], r))[:200]
    cands = base.tolist() + extra
    cos = st.S[i]
    score = [cos[r] + (W * rows.get(r, 0.0) / top if top else 0.0) for r in cands]
    order = sorted(range(len(cands)), key=lambda j: (-score[j], cands[j]))
    hits = [Hit(cands[j], float(score[j])) for j in order]
    return [h.row for h in namespace_first(hits, st.names.__getitem__, len(hits))][:CANDIDATES]


def render(rows: list[int]) -> str:
    return "".join(
        f"{n:>4}  {st.rows[r][3]} {clean(str(st.rows[r][4]))}  "
        f"{clean(str(st.rows[r][1]), 300)}:{st.rows[r][2]}\n"
        for n, r in enumerate(rows, start=1)
    )


def grouped(i: int, lib: str, plain: list[int], direction: str = "out") -> list[int]:
    code = st.lib_code[lib]
    cos = st.S[i]
    shown = list(plain[:HEAD])
    for row in plain[:GROUPED]:
        node = int(st.row_node[row])
        if node < 0:
            continue
        near = type_out(node) if direction == "out" else type_in(node)
        wanted = DEFINING if direction == "out" else {"theorem", "lemma"}
        members = [
            r
            for nb in near.tolist()
            for r in st.node_rows.get(nb, ())
            if st.row_lib[r] == code and str(st.rows[r][3]) in wanted and r not in shown
        ]
        members = sorted(set(members), key=lambda r: (-cos[r], r))[:PER]
        shown.extend(members)
    for row in plain:
        if len(shown) >= N:
            break
        if row not in shown:
            shown.append(row)
    return shown[:N]


rows_out = []
for i, (file, known) in enumerate(st.queries):
    if not st.accepted[i]:
        continue
    lib = known.library
    plain = st.ranked(i, lib, CANDIDATES).tolist()
    lists = {
        "plain": plain[:N],
        "graph": graph_ranked(i, lib)[:N],
        "grouped": grouped(i, lib, plain),
        "grouped-in": grouped(i, lib, plain, "in"),
    }
    rec = {"i": i, "file": file, "library": lib}
    for name, shown in lists.items():
        rec[name] = {
            "covered": bool(st.accepted[i] & set(shown)),
            "bytes": len(render(shown).encode("utf-8")),
            "modules": len({str(st.rows[r][1]) for r in shown}),
        }
    rows_out.append(rec)
for name in ("plain", "graph", "grouped", "grouped-in"):
    for subset, keep in (
        ("all", lambda _: True),
        ("mathlib", lambda r: r["library"] == "mathlib"),
        ("physics", lambda r: r["library"] != "mathlib"),
    ):
        sel = [r for r in rows_out if keep(r)]
        cov = sum(r[name]["covered"] for r in sel)
        size = np.mean([r[name]["bytes"] for r in sel])
        mods = np.mean([r[name]["modules"] for r in sel])
        show(
            f"{name:8} {subset:8} covered {cov}/{len(sel)} ({cov / len(sel):.1%}); mean "
            f"{size:.0f} bytes; "
            f"mean {mods:.1f} files to import"
        )
out.write_text(
    json.dumps({"heldOut": held_out, "W": W, "N": N, "results": rows_out}), encoding="utf-8"
)
