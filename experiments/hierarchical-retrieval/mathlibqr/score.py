"""The lookup on MathlibQR (LeanSearch v2's benchmark), measured once.

usage: python -I score.py <index store> <cache dir> <repo root> <MathlibQR.json> <overlay.json>

MathlibQR.json is untrusted data: it is parsed as JSON, and its strings are only embedded
and compared.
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
from physrag.lookup.oracle import libraries_of_rows, similarities
from physrag.lookup.order import load_order
from physrag.lookup.overlay import load_overlay, overlay_prior
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


store, cache, repo, data, overlay_path = (Path(arg) for arg in sys.argv[1:6])
STYLES = ("q1a_lean", "q1b_latex", "q1c_natural", "q2_slogan", "q3_nickname", "q4_special_case")

registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
index = DenseIndex(live_index(store))
lookup = Lookup(index, order, registry.sources)
libraries = libraries_of_rows(lookup)
names = [str(r[4]) for r in index.rows]
served = np.flatnonzero(np.array([bool(lib) for lib in libraries]))
maths = np.flatnonzero(np.array([lib == "mathlib" for lib in libraries]))
mathlib_row: dict[str, int] = {}
for r in maths:
    mathlib_row.setdefault(names[r], int(r))
every_name = {names[r] for r in served}

records = json.loads(data.read_text(encoding="utf-8"))
if not isinstance(records, list) or len(records) != 200:
    raise SystemExit("MathlibQR.json: expected a list of 200 records")
targets = {}
missing = []
for rec in records:
    row = mathlib_row.get(rec["full_name"])
    if row is None:
        missing.append(rec)
    else:
        targets[rec["id"]] = row
show(
    f"targets: {len(records)}; in the index's Mathlib by full name: {len(targets)}; missing: "
    f"{len(missing)}"
)
show("  missing by kind:", dict(Counter(r["kind"] for r in missing)))
for rec in missing:
    show(f"    {rec['kind']:9} {rec['full_name']}  ({rec['file']})")

queries = [(rec, style, rec[style]) for rec in records for style in STYLES if rec[style]]
show(
    f"queries: {len(queries)}; with a target in the index: "
    f"{sum(1 for r, _, _ in queries if r['id'] in targets)}"
)
exact = [q for q in queries if q[2].strip() in every_name]
show(f"queries that are a declaration's full name, which the lookup answers by name: {len(exact)}")
for rec, style, text in exact:
    show(f"    {style}: {text!r} (target {rec['full_name']})")

embedder = query_embedder(index, index_model(index), threads=None, cache_dir=cache)
started = time.perf_counter()
Q = np.concatenate([embedder.embed([text], query=True) for _, _, text in queries])
show(f"embedded in {time.perf_counter() - started:.1f}s")

overlay = load_overlay(overlay_path)
prior = overlay_prior(overlay, lookup)
if not all(r in set(maths.tolist()) for r in prior):
    raise SystemExit("the overlay lifted a row outside Mathlib")
show(
    f"overlay: {len(prior)} Mathlib rows lifted; targets lifted: "
    f"{sum(1 for r in targets.values() if r in prior)}"
)


def ranked(rows_: np.ndarray, scores: np.ndarray, lifts=None) -> list[int]:
    k = min(CANDIDATES, len(rows_))
    top = np.argpartition(-scores, k - 1)[:k]
    order_ = top[np.lexsort((rows_[top], -scores[top]))]
    hits = [Hit(int(rows_[j]), float(scores[j])) for j in order_]
    return [h.row for h in namespace_first(hits, names.__getitem__, CANDIDATES, lifts)]


runs = {"global": [], "mathlib": [], "mathlib+overlay": []}
for i, (rec, style, _) in enumerate(queries):
    target = targets.get(rec["id"])
    s = similarities(lookup, Q[i : i + 1])
    for run, rows_, lifts in (
        ("global", served, None),
        ("mathlib", maths, None),
        ("mathlib+overlay", maths, prior),
    ):
        if target is None:
            rank = None
        else:
            got = ranked(rows_, s[rows_], lifts)
            rank = got.index(target) + 1 if target in got else None
        runs[run].append((rec, style, rank))


def line(rows_: list) -> str:
    n = len(rows_)
    r = [x[2] for x in rows_]

    def cut(c):
        return sum(1 for x in r if x is not None and x <= c)

    mrr = sum(1 / x for x in r if x is not None and x <= 10) / n
    return (
        f"{n:4}  Hit@1 {cut(1) / n:6.1%}  Hit@5 {cut(5) / n:6.1%}  Hit@10 {cut(10) / n:6.1%}"
        f"  MRR@10 {mrr:.3f}  in 200 {cut(200) / n:6.1%}"
    )


for run, got in runs.items():
    show()
    show(run)
    present = [x for x in got if x[0]["id"] in targets]
    show(f"  {'all 946, missing counted as misses':38} {line(got)}")
    show(f"  {'targets in the index':38} {line(present)}")
    for style in STYLES:
        show(f"  {style:38} {line([x for x in present if x[1] == style])}")
    for level in ("Easy", "Hard"):
        show(f"  {level:38} {line([x for x in present if x[0]['difficulty'] == level])}")
    for kind in ("theorem", "structure", "class", "def", "instance"):
        show(f"  {'kind ' + kind:38} {line([x for x in present if x[0]['kind'] == kind])}")

base = {(r["id"], s): k for r, s, k in runs["mathlib"]}
over = {(r["id"], s): k for r, s, k in runs["mathlib+overlay"]}


def rr(k):
    return 0.0 if k is None or k > 10 else 1 / k


show()
show(
    f"overlay against Mathlib alone: {sum(1 for q in base if rr(over[q]) > rr(base[q]))} wins,"
    f" {sum(1 for q in base if rr(over[q]) < rr(base[q]))} losses"
)
