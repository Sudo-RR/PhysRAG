"""Representations A, B and C on a bounded tuning subset, before rebuilding anything.

    python representation_c.py REPO V2_STORE GRAPH MODELS_DIR TUNING_VECTORS OUT.json

For a fixed subset of answerable tuning queries, the V2 index's best 50 rows of the query's
library form a pool. The V2 index's vectors are representation A (V1's lexical text) for
declarations V1 holds, and B for the rest. Each pool row is embedded again with B (City's
kind, name, module, docstring and elaborated signature) and with C: B followed by one line
naming up to three declarations its statement names, most specific first, each with the first
sentence of its docstring. The pool is ranked by each, and the rankings are compared. Only the
pool is embedded, so no representation can find what the pool misses: this compares ordering.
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
from physrag.dense.records import name_words
from physrag.graph.store import load_graph
from physrag.lookup.context import ContextEngine
from physrag.lookup.engine import namespace_first
from physrag.lookup.quality import load_known_answers

QUERIES, POOL, USES, SENTENCE = 150, 50, 3, 120
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def first_sentence(doc: str) -> str:
    text = " ".join(doc.split())
    text = _SENTENCE_END.split(text, maxsplit=1)[0]
    return text if len(text) <= SENTENCE else text[: SENTENCE - 1] + "…"


def text_b(v2: Side, engine: ContextEngine, row: int) -> str:
    kind, name = v2.index.rows[row][3:5]
    ev = engine.evidence(row)
    parts = [f"{kind} {name}", name_words(str(name)), ev.module, ev.doc.strip()]
    return "\n".join(p for p in [*parts, ev.signature.strip()] if p)


def text_c(v2: Side, engine: ContextEngine, row: int) -> str:
    uses = []
    for other in engine.prerequisites(row, 20):
        doc = engine.evidence(other).doc
        if doc:
            uses.append(f"{v2.names[other]}: {first_sentence(doc)}")
        if len(uses) == USES:
            break
    base = text_b(v2, engine, row)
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
    b_texts = [text_b(v2, engine, r) for r in rows]
    texts = [text_c(v2, engine, r) for r in rows]
    embedder = embed.load(MODELS[LOOKUP_MODEL], models, max_tokens=512)
    tokens = [len(embedder._tokenizer.encode(t).ids) for t in texts]
    with_uses = sum("\nUses " in t for t in texts)
    show(
        f"{len(chosen)} queries, {len(rows):,} pool rows, {with_uses:,} with a Uses line; "
        f"{sum(n >= 512 for n in tokens)} reach the 512-token limit"
    )
    b_vectors = embedder.embed(b_texts)
    c_vectors = embedder.embed(texts)
    b_of = {r: b_vectors[j] for j, r in enumerate(rows)}
    c_of = {r: c_vectors[j] for j, r in enumerate(rows)}
    in_v1 = sum(v2.index.text(r) != b_texts[j] for j, r in enumerate(rows))
    show(f"{in_v1:,} pool rows carry V1's text in the index")
    per = []
    for i in chosen:
        file, known = queries[i]
        answers = set(known.answers)
        pool = pools[i]
        result = {"file": file, "id": known.id}
        for label, score in (
            ("a", lambda r, i=i: float(v2.vectors[r] @ vectors[i])),
            ("b", lambda r, i=i: float(b_of[r] @ vectors[i])),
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
    for label in ("a", "b", "c"):
        summary[label] = {
            "mrr@10": round(sum(rr(q[label]) for q in per) / len(per), 4),
            "hit@10": sum(1 for q in per if q[label] and q[label] <= 10),
        }
    show(f"{len(per)} queries: " + "; ".join(f"{k} {v}" for k, v in summary.items()))
    rng = np.random.default_rng(20261211)
    for new, old in (("b", "a"), ("c", "b"), ("c", "a")):
        better = sum(rr(q[new]) > rr(q[old]) for q in per)
        worse = sum(rr(q[new]) < rr(q[old]) for q in per)
        diffs = np.array([rr(q[new]) - rr(q[old]) for q in per])
        boots = [diffs[rng.integers(0, len(diffs), len(diffs))].mean() for _ in range(2000)]
        low, high = np.percentile(boots, [2.5, 97.5])
        show(
            f"{new} against {old}: {better} improved, {worse} worsened; MRR@10 change "
            f"{diffs.mean():+.4f} (95% interval {low:+.4f} to {high:+.4f})"
        )
    out.write_text(
        json.dumps({"summary": summary, "queries": per}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
