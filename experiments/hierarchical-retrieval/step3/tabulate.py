"""Tabulate physrag quality runs with and without the overlay, per split.

usage: python -I tabulate.py <runs/step3> <repo root> <overlay.json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


runs, repo, overlay_path = (Path(a) for a in sys.argv[1:4])
FILES = {
    "known-answers": repo / "benchmarks/known-answers.yaml",
    **{
        n: repo / f"benchmarks/query-sets/{n}.yaml"
        for n in (
            "mathlib-100",
            "mathlib-1000",
            "mathlib-overview",
            "mathlib-undergrad",
            "physlib-api-maps",
        )
    },
}
used_names = set(json.loads(overlay_path.read_text(encoding="utf-8"))["declarations"])
rows = []
for name, path in FILES.items():
    answers = {
        q["id"]: q["answers"] for q in yaml.safe_load(path.read_text(encoding="utf-8"))["queries"]
    }
    base = {
        q["id"]: q
        for q in json.loads((runs / f"{name}-base.json").read_text(encoding="utf-8"))["queries"]
    }
    lifted = {
        q["id"]: q
        for q in json.loads((runs / f"{name}-overlay.json").read_text(encoding="utf-8"))["queries"]
    }
    if base.keys() != lifted.keys():
        raise SystemExit("the two runs hold different queries")
    for qid, b in base.items():
        rows.append(
            {
                "file": name,
                "held_out": b["held_out"],
                "library": b["library"],
                "used": any(a in used_names for a in answers[qid]),
                "base": b["rank"],
                "overlay": lifted[qid]["rank"],
            }
        )


def rr(rank):
    return 0.0 if rank is None else 1 / rank


def line(group, key):
    n = len(group)
    hits = [sum(1 for r in group if r[key] is not None and r[key] <= c) for c in (1, 5, 10)]
    mrr = sum(rr(r[key]) for r in group) / n
    return (
        f"{n:5}  hit@1 {hits[0] / n:6.1%}  @5 {hits[1] / n:6.1%}"
        f"  @10 {hits[2] / n:6.1%}  MRR {mrr:.3f}"
    )


def paired(group):
    wins = sum(1 for r in group if rr(r["overlay"]) > rr(r["base"]))
    losses = sum(1 for r in group if rr(r["overlay"]) < rr(r["base"]))
    return f"{wins} wins, {losses} losses"


for split, held in (("tuning", False), ("held out", True)):
    show(f"== {split}")
    part = [r for r in rows if r["held_out"] == held]
    groups = {
        "all queries": part,
        "Mathlib queries": [r for r in part if r["library"] == "mathlib"],
        "  used": [r for r in part if r["library"] == "mathlib" and r["used"]],
        "  not used": [r for r in part if r["library"] == "mathlib" and not r["used"]],
        "other libraries": [r for r in part if r["library"] != "mathlib"],
    }
    for label, group in groups.items():
        if not group:
            continue
        show(f"  {label:16} base    {line(group, 'base')}")
        show(f"  {'':16} overlay {line(group, 'overlay')}   {paired(group)}")
    show("  by file (MRR base -> overlay):")
    for name in FILES:
        group = [r for r in part if r["file"] == name]
        mb = sum(rr(r["base"]) for r in group) / len(group)
        mo = sum(rr(r["overlay"]) for r in group) / len(group)
        show(f"    {name:18} {len(group):4}  {mb:.3f} -> {mo:.3f}   {paired(group)}")
