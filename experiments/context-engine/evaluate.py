"""Compare the frozen V1 index with the V2 index on one split of the frozen query sets.

    python evaluate.py REPO V1_STORE V2_STORE VECTORS.npy tuning|held-out OUT.json

Each query is ranked as the lookup ranks one library: exact cosine over the library's rows,
the best 200, then namespace-first ordering. Three comparisons:

- ``v1`` and ``v2``: each index whole, each query's answers as that index holds them;
- ``v1-common`` and ``v2-common``: both indexes cut to the declaration names they share, so
  the two differ only in the text that was embedded (representation A against B).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import CANDIDATES, Lookup, namespace_first
from physrag.lookup.oracle import libraries_of_rows
from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry

FILES = [
    "benchmarks/known-answers.yaml",
    "benchmarks/query-sets/mathlib-100.yaml",
    "benchmarks/query-sets/mathlib-1000.yaml",
    "benchmarks/query-sets/mathlib-undergrad.yaml",
    "benchmarks/query-sets/mathlib-overview.yaml",
    "benchmarks/query-sets/physlib-api-maps.yaml",
]


def show(*parts: object) -> None:
    sys.stdout.write(" ".join(str(p) for p in parts) + "\n")
    sys.stdout.flush()


class Side:
    def __init__(self, repo: Path, store: Path, keep: set[str] | None = None) -> None:
        registry = load_registry(repo / "config/sources.yaml")
        self.order = load_order(repo / "config/lookup.yaml", registry)
        self.index = DenseIndex(live_index(store))
        lookup = Lookup(self.index, self.order, registry.sources)
        self.names = [str(r[4]) for r in self.index.rows]
        libraries = libraries_of_rows(lookup)
        self.lib_rows: dict[str, np.ndarray] = {}
        for lib in sorted({lib for lib in libraries if lib}):
            rows = [
                r
                for r, x in enumerate(libraries)
                if x == lib and (keep is None or self.names[r] in keep)
            ]
            self.lib_rows[lib] = np.array(rows, dtype=np.int64)
        self.vectors = self.index.vectors

    def rank(self, vector: np.ndarray, library: str) -> list[int]:
        rows = self.lib_rows[library]
        scores = np.asarray(self.vectors[rows] @ vector, dtype=np.float32)
        k = min(CANDIDATES, len(rows))
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.lexsort((rows[top], -scores[top]))]
        hits = [Hit(int(rows[j]), float(scores[j])) for j in top]
        return [h.row for h in namespace_first(hits, self.names.__getitem__, CANDIDATES)]


def measure(side: Side, queries: list[tuple[str, object]], vectors: np.ndarray) -> dict:
    per: list[dict] = []
    for i, (file, known) in enumerate(queries):
        answers = set(known.answers)  # type: ignore[attr-defined]
        library = known.library  # type: ignore[attr-defined]
        held = [r for r in side.lib_rows[library].tolist() if side.names[r] in answers]
        if not held:
            per.append({"file": file, "id": known.id, "answerable": False, "rank": None})  # type: ignore[attr-defined]
            continue
        ranked = side.rank(vectors[i], library)
        rank = next((p for p, r in enumerate(ranked, 1) if side.names[r] in answers), None)
        per.append({"file": file, "id": known.id, "answerable": True, "rank": rank})  # type: ignore[attr-defined]
    return {"queries": per, "summary": summarise(per)}


def summarise(per: list[dict]) -> dict:
    out: dict[str, dict] = {}
    groups = {"all": per}
    for q in per:
        groups.setdefault(Path(q["file"]).stem, []).append(q)
    for name, qs in groups.items():
        n = len(qs)
        ranks = [q["rank"] for q in qs]
        out[name] = {
            "queries": n,
            "answerable": sum(q["answerable"] for q in qs),
            "mrr@10": round(sum(1 / r for r in ranks if r and r <= 10) / n, 4),
            "hit@1": sum(1 for r in ranks if r and r <= 1),
            "hit@5": sum(1 for r in ranks if r and r <= 5),
            "hit@10": sum(1 for r in ranks if r and r <= 10),
            "recall@200": sum(1 for r in ranks if r and r <= 200),
        }
    return out


def main() -> None:
    repo, v1_store, v2_store, vectors_path = map(Path, sys.argv[1:5])
    split, out = sys.argv[5], Path(sys.argv[6])
    held_out = split == "held-out"
    v1, v2 = Side(repo, v1_store), Side(repo, v2_store)
    queries = [
        (file, known)
        for file in FILES
        for known in load_known_answers(repo / file, v1.order)
        if known.held_out == held_out
    ]
    vectors = np.load(vectors_path)
    if len(vectors) != len(queries):
        raise SystemExit(f"{len(vectors)} vectors for {len(queries)} queries")
    common = set(v1.names) & set(v2.names)
    show(
        f"{split}: {len(queries)} queries; v1 {len(v1.names):,} rows, v2 {len(v2.names):,}, "
        f"common names {len(common):,}"
    )
    result = {}
    for label, side in (
        ("v1", v1),
        ("v2", v2),
        ("v1-common", Side(repo, v1_store, common)),
        ("v2-common", Side(repo, v2_store, common)),
    ):
        result[label] = measure(side, queries, vectors)
        s = result[label]["summary"]["all"]
        show(
            f"{label:10} answerable {s['answerable']} MRR@10 {s['mrr@10']:.4f} Hit@1 "
            f"{s['hit@1']} Hit@10 {s['hit@10']} ({s['hit@10'] / s['queries']:.1%}) "
            f"recall@200 {s['recall@200']} ({s['recall@200'] / s['queries']:.1%})"
        )
    for label in ("v1", "v2", "v1-common", "v2-common"):
        for name, s in sorted(result[label]["summary"].items()):
            if name != "all":
                show(
                    f"  {label:10} {name:20} n {s['queries']:4} answerable {s['answerable']:4} "
                    f"MRR@10 {s['mrr@10']:.4f} Hit@10 {s['hit@10']:4} R@200 {s['recall@200']:4}"
                )
    a = {q["id"]: q["rank"] for q in result["v1-common"]["queries"]}
    b = {q["id"]: q["rank"] for q in result["v2-common"]["queries"]}

    def rr(r: int | None) -> float:
        return 1 / r if r and r <= 10 else 0.0

    better = sum(rr(b[k]) > rr(a[k]) for k in a)
    worse = sum(rr(b[k]) < rr(a[k]) for k in a)
    show(f"representation B against A on common names: {better} improved, {worse} worsened")
    out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
