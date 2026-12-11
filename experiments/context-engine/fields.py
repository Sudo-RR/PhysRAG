"""Priority 1: independently embedded fields against the combined text, within fixed pools.

    python fields.py REPO V2_STORE MODELS_DIR TUNING_VECTORS OUT.json [QUERIES]

For a fixed subset of answerable tuning queries (chosen by hash), V2's best 50 rows of the
query's library form a pool. Each pool row's fields are embedded apart with bge-small: its
name (kind, name and name words), its elaborated signature, and its docstring (when it has
one). The index's own vector is the control. Combinations fixed before running: each field
alone, the max over fields, the max over fields and control, reciprocal rank fusion (k=60),
and the mean of available scores. This compares ordering within pools; it cannot measure
recall, since nothing outside the pool is scored.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import FILES, Side, show

from physrag.dense import embed
from physrag.dense.models import LOOKUP_MODEL, MODELS
from physrag.dense.records import name_words
from physrag.lookup.context import ContextEngine
from physrag.lookup.quality import load_known_answers

POOL, RRF_K = 50, 60
FIELDS = ("name", "signature", "doc")


def main() -> None:
    repo, store, models = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    vectors, out = np.load(sys.argv[4]), Path(sys.argv[5])
    count = int(sys.argv[6]) if len(sys.argv) > 6 else 200
    side = Side(repo, store)
    engine = ContextEngine(side.index)
    queries = [
        (f, k) for f in FILES for k in load_known_answers(repo / f, side.order) if not k.held_out
    ]
    if len(vectors) != len(queries):
        raise SystemExit("query vectors do not match the tuning queries")
    order = sorted(
        range(len(queries)),
        key=lambda i: hashlib.sha256(f"f:{queries[i][1].id}".encode()).hexdigest(),
    )
    chosen = []
    for i in order:
        k = queries[i][1]
        if any(side.names[r] in set(k.answers) for r in side.lib_rows[k.library].tolist()):
            chosen.append(i)
        if len(chosen) == count:
            break
    pools = {i: side.rank(vectors[i], queries[i][1].library)[:POOL] for i in chosen}
    rows = sorted({r for p in pools.values() for r in p})
    texts: dict[str, dict[int, str]] = {f: {} for f in FIELDS}
    for r in rows:
        kind, name = side.index.rows[r][3:5]
        ev = engine.evidence(r)
        texts["name"][r] = f"{kind} {name}\n{name_words(str(name))}"
        texts["signature"][r] = ev.signature
        if ev.doc.strip():
            texts["doc"][r] = ev.doc.strip()
    embedder = embed.load(MODELS[LOOKUP_MODEL], models, max_tokens=512, batch_size=32)
    field_vec: dict[str, dict[int, np.ndarray]] = {}
    truncation = {}
    for f in FIELDS:
        keys = list(texts[f])
        tokens = [len(embedder._tokenizer.encode(texts[f][r]).ids) for r in keys]
        truncation[f] = {"texts": len(keys), "at_limit": int(sum(t >= 512 for t in tokens))}
        vecs = embedder.embed([texts[f][r] for r in keys])
        field_vec[f] = dict(zip(keys, vecs, strict=True))
        show(f"{f}: {len(keys):,} texts, {truncation[f]['at_limit']} at the 512-token limit")

    methods = ["control", *FIELDS, "max-fields", "max-all", "rrf", "mean"]
    per = []
    for i in chosen:
        file, known = queries[i]
        q, pool, answers = vectors[i], pools[i], set(known.answers)
        score = {"control": {r: float(side.vectors[r] @ q) for r in pool}}
        for f in FIELDS:
            score[f] = {r: float(field_vec[f][r] @ q) for r in pool if r in field_vec[f]}
        ranks = {
            m: {r: p for p, r in enumerate(sorted(score[m], key=lambda r, m=m: -score[m][r]), 1)}
            for m in ("control", *FIELDS)
        }
        score["max-fields"] = {r: max(score[f].get(r, -1.0) for f in FIELDS) for r in pool}
        score["max-all"] = {r: max(score["max-fields"][r], score["control"][r]) for r in pool}
        score["rrf"] = {
            r: sum(1 / (RRF_K + ranks[m][r]) for m in ranks if r in ranks[m]) for r in pool
        }
        score["mean"] = {
            r: float(np.mean([score[m][r] for m in ("control", *FIELDS) if r in score[m]]))
            for r in pool
        }
        result = {"file": Path(file).stem, "id": known.id}
        for m in methods:
            ranked = sorted(score[m], key=lambda r, m=m: (-score[m][r], r))
            result[m] = next((p for p, r in enumerate(ranked, 1) if side.names[r] in answers), None)
        per.append(result)

    def rr(r: int | None) -> float:
        return 1 / r if r and r <= 10 else 0.0

    summary = {
        m: {
            "mrr@10": round(sum(rr(q[m]) for q in per) / len(per), 4),
            "hit@10": sum(1 for q in per if q[m] and q[m] <= 10),
        }
        for m in methods
    }
    show(f"{len(per)} queries, {len(rows):,} pool rows")
    rng = np.random.default_rng(20261211)
    for m in methods:
        diffs = np.array([rr(q[m]) - rr(q["control"]) for q in per])
        boots = [diffs[rng.integers(0, len(diffs), len(diffs))].mean() for _ in range(2000)]
        low, high = np.percentile(boots, [2.5, 97.5])
        show(
            f"{m:10} MRR@10 {summary[m]['mrr@10']:.4f} Hit@10 {summary[m]['hit@10']:3}  vs control "
            f"{diffs.mean():+.4f} ({low:+.4f} to {high:+.4f}) +{int((diffs > 0).sum())} "
            f"-{int((diffs < 0).sum())}"
        )
    files = sorted({q["file"] for q in per})
    for f in files:
        qs = [q for q in per if q["file"] == f]
        line = "  ".join(f"{m} {sum(rr(q[m]) for q in qs) / len(qs):.3f}" for m in methods)
        show(f"  {f:18} n {len(qs):3}  {line}")
    out.write_text(
        json.dumps({"summary": summary, "truncation": truncation, "queries": per}, indent=1) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
