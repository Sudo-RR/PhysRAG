"""Held-out analysis of physrag quality reports: base against graph, per file and library, with
a paired bootstrap interval for the change in MRR@10, and how many answers the lookup's 200
candidates missed that the graph ranking puts in the first 10.

usage: python -I analyze.py <store> <repo> <vectors> <graph dir> <base dir> <graph reports dir>
  <out json>
Base reports: <base dir>/<file>-base.json; graph reports: <reports>/<file>-graph.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import FILES, Setup, show

store, repo, vectors, graph_dir, base_dir, graph_reports, out = (Path(a) for a in sys.argv[1:8])
st = Setup(store, repo, vectors, graph_dir, held_out=True)
in200 = {}
for i, (file, known) in enumerate(st.queries):
    if st.accepted[i]:
        in200[(Path(file).stem, known.id)] = (
            st.first_accepted(i, st.ranked(i, known.library)) is not None
        )


def ranks(path: Path) -> dict[str, dict]:
    report = json.loads(path.read_text(encoding="utf-8"))
    return {q["id"]: q for q in report["queries"] if q["held_out"]}


rows = []
for file in FILES:
    stem = Path(file).stem
    base = ranks(base_dir / f"{stem}-base.json")
    graph = ranks(graph_reports / f"{stem}-graph.json")
    if set(base) != set(graph):
        raise SystemExit(f"{stem}: the reports hold different queries")
    for qid in sorted(base):
        rows.append(
            {
                "file": stem,
                "id": qid,
                "library": base[qid]["library"],
                "base": base[qid]["rank"],
                "graph": graph[qid]["rank"],
                "in200": in200.get((stem, qid)),
            }
        )


def rr(rank: int | None) -> float:
    return 1.0 / rank if rank else 0.0


def summary(sel: list[dict], arm: str) -> dict:
    r = [q[arm] for q in sel]
    return {
        "n": len(sel),
        "mrr": float(np.mean([rr(x) for x in r])) if sel else 0.0,
        "hit1": sum(x == 1 for x in r),
        "hit5": sum(bool(x) and x <= 5 for x in r),
        "hit10": sum(bool(x) for x in r),
    }


rng = np.random.default_rng(20261210)


def bootstrap(sel: list[dict], reps: int = 10000) -> tuple[float, float, float]:
    d = np.array([rr(q["graph"]) - rr(q["base"]) for q in sel])
    if not len(d):
        return 0.0, 0.0, 0.0
    idx = rng.integers(0, len(d), size=(reps, len(d)))
    means = d[idx].mean(axis=1)
    return float(d.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


report = {}
groups = {
    "all": rows,
    "mathlib": [q for q in rows if q["library"] == "mathlib"],
    "physics": [q for q in rows if q["library"] != "mathlib"],
}
groups.update(
    {f"file:{Path(f).stem}": [q for q in rows if q["file"] == Path(f).stem] for f in FILES}
)
for name, sel in groups.items():
    if not sel:
        continue
    b, g = summary(sel, "base"), summary(sel, "graph")
    up = sum(rr(q["graph"]) > rr(q["base"]) for q in sel)
    down = sum(rr(q["graph"]) < rr(q["base"]) for q in sel)
    mean, lo, hi = bootstrap(sel)
    recovered = sum(1 for q in sel if q["in200"] is False and q["graph"])
    report[name] = {
        "base": b,
        "graph": g,
        "improved": up,
        "worsened": down,
        "unchanged": len(sel) - up - down,
        "deltaMrr": mean,
        "ci95": [lo, hi],
        "recoveredFromBeyond200": recovered,
        "beyond200": sum(1 for q in sel if q["in200"] is False),
    }
    show(
        f"{name:28} n {b['n']:4} MRR {b['mrr']:.4f} -> {g['mrr']:.4f} ({mean:+.4f}, 95% CI "
        f"{lo:+.4f}..{hi:+.4f}) "
        f"Hit@1 {b['hit1']}->{g['hit1']} Hit@5 {b['hit5']}->{g['hit5']} Hit@10 "
        f"{b['hit10']}->{g['hit10']} "
        f"+{up} -{down} ={len(sel) - up - down}; beyond 200: {report[name]['beyond200']}, now in "
        f"top 10: {recovered}"
    )
out.write_text(json.dumps({"summary": report, "queries": rows}, indent=1), encoding="utf-8")
