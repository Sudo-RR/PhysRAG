"""MathlibQR (LeanSearch v2's benchmark) with and without the graph ranking, through the
lookup service as `physrag quality --graph` runs it: the rank of each query's target in the
lookup's Mathlib group of 10. Measured once; nothing was tuned on it.

usage: python -I mathlibqr_graph.py <index store> <cache dir> <repo root> <MathlibQR.json>
  <graph dir> <out json>

MathlibQR.json is untrusted data: it is parsed as JSON, and its strings are only embedded
and compared.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from physrag.graph.store import load_graph
from physrag.lookup.order import load_order
from physrag.lookup.service import LookupService
from physrag.registry.loader import load_registry


def show(*parts: object) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(" ".join(str(part) for part in parts) + "\n")
    sys.stdout.flush()


store, cache, repo, data, graph_dir, out = (Path(arg) for arg in sys.argv[1:7])
STYLES = ("q1a_lean", "q1b_latex", "q1c_natural", "q2_slogan", "q3_nickname", "q4_special_case")
registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
common = {"verify": False, "threads": None, "cache_dir": cache}
plain = LookupService(store, order, registry.sources, **common)
graph = LookupService(store, order, registry.sources, graph=load_graph(graph_dir), **common)
rows = plain._index.rows
in_mathlib = {str(r[4]) for r in rows if str(r[0]) == "mathlib"}

records = json.loads(data.read_text(encoding="utf-8"))
if not isinstance(records, list) or len(records) != 200:
    raise SystemExit("MathlibQR.json: expected a list of 200 records")
queries = [
    (rec, style, str(rec[style]))
    for rec in records
    for style in STYLES
    if rec[style] and rec["full_name"] in in_mathlib
]
show(f"answerable queries: {len(queries)} (targets in the index's Mathlib by full name)")


def rank(service: LookupService, text: str, target: str) -> int | None:
    answer = service.answer(text, mathematics=True, per_library=10)
    for group in answer["groups"]:
        if group["library"] == "mathlib":
            names = [hit["name"] for hit in group["hits"]]
            return names.index(target) + 1 if target in names else None
    return None


results = []
for rec, style, text in queries:
    results.append(
        {
            "id": rec["id"],
            "style": style,
            "plain": rank(plain, text, rec["full_name"]),
            "graph": rank(graph, text, rec["full_name"]),
        }
    )


def rr(r: int | None) -> float:
    return 1.0 / r if r else 0.0


def line(sel: list[dict], arm: str) -> str:
    n = len(sel)
    hits = [q[arm] for q in sel]
    return (
        f"n {n:4}  Hit@1 {sum(h == 1 for h in hits) / n:6.1%}  "
        f"Hit@10 {sum(bool(h) for h in hits) / n:6.1%}  MRR@10 {np.mean([rr(h) for h in hits]):.3f}"
    )


for label, sel in [("all", results)] + [
    (style, [q for q in results if q["style"] == style]) for style in STYLES
]:
    up = sum(rr(q["graph"]) > rr(q["plain"]) for q in sel)
    down = sum(rr(q["graph"]) < rr(q["plain"]) for q in sel)
    show(f"{label:16} plain {line(sel, 'plain')} | graph {line(sel, 'graph')} | +{up} -{down}")
out.write_text(json.dumps(results, indent=1), encoding="utf-8")
