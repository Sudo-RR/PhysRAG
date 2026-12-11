"""Representation C against B on a bounded tuning subset, before rebuilding anything.

    python representation_c.py REPO V2_STORE GRAPH MODELS_DIR TUNING_VECTORS OUT.json

For a fixed subset of answerable tuning queries, the V2 index's best 100 rows of the query's
library form a pool. Each pool row is embedded again with representation C: representation B
followed by one line naming up to three declarations its statement names, most specific first,
each with the first sentence of its docstring. The pool is then ranked by B's vectors and by
C's, and the two rankings are compared. Only the pool is embedded, so C cannot find what B's
best 100 miss; the comparison is of ordering.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import FILES, Side, show

from physrag.dense import embed
from physrag.dense.index import Hit
from physrag.dense.models import LOOKUP_MODEL, MODELS
from physrag.graph.store import load_graph
from physrag.lookup.context import ContextEngine
from physrag.lookup.engine import namespace_first
from physrag.lookup.quality import load_known_answers

QUERIES, POOL, USES, SENTENCE = 200, 100, 3, 120
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def first_sentence(doc: str) -> str:
    text = " ".join(doc.split())
    text = _SENTENCE_END.split(text, maxsplit=1)[0]
    return text if len(text) <= SENTENCE else text[: SENTENCE - 1] + "…"


def text_c(v2: Side, engine: ContextEngine, row: int) -> str:
    uses = []
    for other in engine.prerequisites(row, 20):
        doc = engine.evidence(other).doc
        if doc:
            uses.append(f"{v2.names[other]}: {first_sentence(doc)}")
        if len(uses) == USES:
            break
    base = v2.index.text(row)
    return base + ("\nUses " + "; ".join(uses) if uses else "")


def main() -> None:
    repo, store, graph_dir, models = map(Path, sys.argv[1:5])
    vectors, out = np.load(sys.argv[5]), Path(sys.argv[6])
    v2 = Side(repo, store)
    engine = ContextEngine(v2.index, load_graph(graph_dir))
    queries = [
        (file, known)
        for file in FILES
        for known in load_known_answers(repo / file, v2.order)
        if not known.held_out
    ]
    if len(vectors) != len(queries):
        raise SystemExit("query vectors do not match the tuning queries")
    order = sorted(
        range(len(queries)),
        key=lambda i: hashlib.sha256(f"c:{queries[i][1].id}".encode()).hexdigest(),
    )
    chosen = []
    for i in order:
        known = queries[i][1]
        rows = v2.lib_rows[known.library]
        if any(v2.names[r] in set(known.answers) for r in rows.tolist()):
            chosen.append(i)
        if len(chosen) == QUERIES:
            break
    pools = {i: v2.rank(vectors[i], queries[i][1].library)[:POOL] for i in chosen}
    rows = sorted({r for pool in pools.values() for r in pool})
    texts = [text_c(v2, engine, r) for r in rows]
    embedder = embed.load(MODELS[LOOKUP_MODEL], models, max_tokens=512)
    tokens = [len(embedder._tokenizer.encode(t).ids) for t in texts]
    with_uses = sum("\nUses " in t for t in texts)
    show(
        f"{len(chosen)} queries, {len(rows):,} pool rows, {with_uses:,} with a Uses line; "
        f"{sum(n >= 512 for n in tokens)} reach the 512-token limit"
    )
    c_vectors = embedder.embed(texts)
    c_of = {r: c_vectors[j] for j, r in enumerate(rows)}
    per = []
    for i in chosen:
        file, known = queries[i]
        answers = set(known.answers)
        pool = pools[i]
        result = {"file": file, "id": known.id}
        for label, score in (
            ("b", lambda r, i=i: float(v2.vectors[r] @ vectors[i])),
            ("c", lambda r, i=i: float(c_of[r] @ vectors[i])),
        ):
            hits = sorted((Hit(r, score(r)) for r in pool), key=lambda h: (-h.score, h.row))
            ranked = [h.row for h in namespace_first(hits, v2.names.__getitem__, len(hits))]
            result[label] = next(
                (p for p, r in enumerate(ranked, 1) if v2.names[r] in answers), None
            )
        per.append(result)

    def rr(r: int | None) -> float:
        return 1 / r if r and r <= 10 else 0.0

    summary = {}
    for label in ("b", "c"):
        summary[label] = {
            "mrr@10": round(sum(rr(q[label]) for q in per) / len(per), 4),
            "hit@10": sum(1 for q in per if q[label] and q[label] <= 10),
        }
    better = sum(rr(q["c"]) > rr(q["b"]) for q in per)
    worse = sum(rr(q["c"]) < rr(q["b"]) for q in per)
    diffs = np.array([rr(q["c"]) - rr(q["b"]) for q in per])
    rng = np.random.default_rng(20261211)
    boots = [diffs[rng.integers(0, len(diffs), len(diffs))].mean() for _ in range(2000)]
    low, high = np.percentile(boots, [2.5, 97.5])
    show(
        f"B: {summary['b']}  C: {summary['c']}  C improved {better}, worsened {worse}; "
        f"MRR change {diffs.mean():+.4f} (95% interval {low:+.4f} to {high:+.4f})"
    )
    out.write_text(
        json.dumps({"summary": summary, "queries": per}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
