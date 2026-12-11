"""Priority 3: can matched child declarations identify the parent a concept query wants?

    python parents.py REPO STORE TUNING_VECTORS OUT.json

A declaration's parent is the declaration named by its name's longest proper dotted prefix,
in the same library (``Finset.sum_le_sum`` -> ``Finset``), when the index holds one. Rules
fixed before running, on the frozen tuning queries only, with no new embeddings:

- reachability: for answers outside the lookup's best 200, how often the answer is the
  parent of a row in the best 200, or of a row in the best 20;
- promotion: in the lookup's order, a parent with at least M children among the best N rows
  is placed just above its highest-ranked child, unless already above it. Each declaration
  keeps its own identity; nothing is merged. Variants: M in {2, 3}, N = 20.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import FILES, Side, show

from physrag.lookup.quality import load_known_answers

TOP = 20
VARIANTS = (2, 3)


def parent_of(name: str) -> str | None:
    head, dot, _tail = name.rpartition(".")
    return head if dot and head else None


def promote(order: list[int], names: list[str], by_name: dict[str, int], least: int) -> list[int]:
    children: dict[str, list[int]] = defaultdict(list)
    for position, row in enumerate(order[:TOP]):
        parent = parent_of(names[row])
        if parent is not None and parent in by_name:
            children[parent].append(position)
    result = list(order)
    for parent, positions in sorted(children.items(), key=lambda item: item[1][0]):
        if len(positions) < least:
            continue
        row = by_name[parent]
        first = result.index(order[positions[0]])
        if row in result[:first]:
            continue
        if row in result:
            result.remove(row)
            first = result.index(order[positions[0]])
        result.insert(first, row)
    return result


def main() -> None:
    repo, store, vectors, out = (
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        np.load(sys.argv[3]),
        Path(sys.argv[4]),
    )
    side = Side(repo, store)
    queries = [
        (f, k) for f in FILES for k in load_known_answers(repo / f, side.order) if not k.held_out
    ]
    if len(vectors) != len(queries):
        raise SystemExit("query vectors do not match the tuning queries")
    by_name: dict[str, dict[str, int]] = {}
    has_children: dict[str, set[str]] = {}
    for lib, rows in side.lib_rows.items():
        names = {side.names[r]: int(r) for r in rows.tolist()}
        by_name[lib] = names
        has_children[lib] = {p for n in names if (p := parent_of(n)) in names}
    per = []
    for i, (file, known) in enumerate(queries):
        answers, lib = set(known.answers), known.library
        order = side.rank(vectors[i], lib)

        def first(ranked: list[int], answers: set[str] = answers) -> int | None:
            return next((p for p, r in enumerate(ranked, 1) if side.names[r] in answers), None)

        pool_parents = {parent_of(side.names[r]) for r in order}
        top_parents = {parent_of(side.names[r]) for r in order[:TOP]}
        result = {
            "file": Path(file).stem,
            "id": known.id,
            "answer_is_parent": bool(answers & has_children[lib]),
            "lookup": first(order),
            "reach200": bool(answers & pool_parents),
            "reach20": bool(answers & top_parents),
        }
        for least in VARIANTS:
            result[f"promote{least}"] = first(promote(order, side.names, by_name[lib], least))
        per.append(result)

    def rr(r: int | None) -> float:
        return 1 / r if r and r <= 10 else 0.0

    methods = ["lookup", *(f"promote{m}" for m in VARIANTS)]
    lost = [q for q in per if q["lookup"] is None]
    show(
        f"{len(per)} tuning queries; answers that are parents: "
        f"{sum(q['answer_is_parent'] for q in per)}; candidate losses {len(lost)}, of which "
        f"the answer is a parent {sum(q['answer_is_parent'] for q in lost)}, the parent of a "
        f"best-200 row {sum(q['reach200'] for q in lost)}, of a best-20 row "
        f"{sum(q['reach20'] for q in lost)}"
    )
    rng = np.random.default_rng(20261211)
    for m in methods:
        diffs = np.array([rr(q[m]) - rr(q["lookup"]) for q in per])
        boots = [diffs[rng.integers(0, len(diffs), len(diffs))].mean() for _ in range(2000)]
        low, high = np.percentile(boots, [2.5, 97.5])
        hit10 = sum(1 for q in per if q[m] and q[m] <= 10)
        show(
            f"{m:9} MRR@10 {sum(rr(q[m]) for q in per) / len(per):.4f} Hit@10 {hit10}  vs lookup "
            f"{diffs.mean():+.4f} ({low:+.4f} to {high:+.4f}) +{int((diffs > 0).sum())} "
            f"-{int((diffs < 0).sum())}"
        )
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for q in per:
        c = counts[q["file"]]
        c["n"] += 1
        c["parent answers"] += q["answer_is_parent"]
        c["lost"] += q["lookup"] is None
        c["lost, reachable via best 20"] += q["lookup"] is None and q["reach20"]
    for f in sorted(counts):
        qs = [q for q in per if q["file"] == f]
        line = "  ".join(f"{m} {sum(rr(q[m]) for q in qs) / len(qs):.3f}" for m in methods)
        show(f"  {f:18} {dict(counts[f])}  {line}")
    out.write_text(json.dumps({"queries": per}, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
