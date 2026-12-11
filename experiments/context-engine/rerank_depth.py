"""Roadmap item 6: re-rank each query's best 50 instead of its best 10.

    python rerank_depth.py REPO V1_STORE MODELS_DIR TUNING_VECTORS OUT.json [QUERIES]

On a fixed subset of the frozen tuning queries (chosen by hash), the V1 lookup's best 50 of
the query's library are scored once by the cross-encoder the lookup offers
(gte-reranker-modernbert-base, full precision). Three orders are compared: the lookup alone,
the best 10 re-ranked (as ``--rerank`` does today), and the best 50 re-ranked. The time to
score each query's 50 is recorded.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import FILES, Side, show

from physrag.dense import rerank
from physrag.dense.models import RERANK_MODEL, RERANKERS
from physrag.lookup.quality import load_known_answers

DEPTH = 50


def main() -> None:
    repo, store, models = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    vectors, out = np.load(sys.argv[4]), Path(sys.argv[5])
    count = int(sys.argv[6]) if len(sys.argv) > 6 else 300
    side = Side(repo, store)
    queries = [
        (file, known)
        for file in FILES
        for known in load_known_answers(repo / file, side.order)
        if not known.held_out
    ]
    if len(vectors) != len(queries):
        raise SystemExit("query vectors do not match the tuning queries")
    order = sorted(
        range(len(queries)),
        key=lambda i: hashlib.sha256(f"r:{queries[i][1].id}".encode()).hexdigest(),
    )[:count]
    reranker = rerank.load(RERANKERS[RERANK_MODEL], models)
    per, seconds = [], []
    for done, i in enumerate(order, 1):
        file, known = queries[i]
        answers = set(known.answers)
        base = side.rank(vectors[i], known.library)[:DEPTH]
        started = time.perf_counter()
        scores = reranker.scores(known.query, [side.index.text(r) for r in base])
        seconds.append(time.perf_counter() - started)
        by = dict(zip(base, scores, strict=True))
        top10 = sorted(base[:10], key=lambda r: -by[r]) + base[10:]
        top50 = sorted(base, key=lambda r: -by[r])

        def first(ranked: list[int], answers: set[str] = answers) -> int | None:
            return next((p for p, r in enumerate(ranked, 1) if side.names[r] in answers), None)

        per.append(
            {
                "file": Path(file).stem,
                "id": known.id,
                "lookup": first(base),
                "rerank10": first(top10),
                "rerank50": first(top50),
            }
        )
        if done % 50 == 0:
            show(f"{done} queries, {np.median(seconds):.2f}s median to score 50")

    def rr(r: int | None) -> float:
        return 1 / r if r and r <= 10 else 0.0

    summary = {}
    for label in ("lookup", "rerank10", "rerank50"):
        summary[label] = {
            "mrr@10": round(sum(rr(q[label]) for q in per) / len(per), 4),
            "hit@1": sum(1 for q in per if q[label] == 1),
            "hit@10": sum(1 for q in per if q[label] and q[label] <= 10),
        }
    show(f"{len(per)} tuning queries: " + "; ".join(f"{k} {v}" for k, v in summary.items()))
    rng = np.random.default_rng(20261211)
    for new, old in (("rerank10", "lookup"), ("rerank50", "lookup"), ("rerank50", "rerank10")):
        diffs = np.array([rr(q[new]) - rr(q[old]) for q in per])
        boots = [diffs[rng.integers(0, len(diffs), len(diffs))].mean() for _ in range(2000)]
        low, high = np.percentile(boots, [2.5, 97.5])
        show(
            f"{new} against {old}: {int((diffs > 0).sum())} improved, {int((diffs < 0).sum())} "
            f"worsened; MRR@10 {diffs.mean():+.4f} (95% interval {low:+.4f} to {high:+.4f})"
        )
    show(
        f"scoring 50: median {np.median(seconds):.2f}s, p95 {np.percentile(seconds, 95):.2f}s "
        f"per query (10 would take about a fifth)"
    )
    out.write_text(
        json.dumps({"summary": summary, "queries": per}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
