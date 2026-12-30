"""Save what the ranked lookup computes for each benchmark query, for experiments without the models (README.md)

usage: python dump.py <store> <cache dir> <repo root> <trees dir> <out dir> <shard> <shards> <bench.jsonl>...

Per query, in train.py's collected format (questions-*.jsonl, features-*.npz): the pool, every candidate's first-stage
signals, and the shipped first trees' scores. Also rerank-*.jsonl: the reranker's score for the first DEPTH candidates
in the first trees' order, and each search's first 1,000 rows (bge-small, Qwen, keywords). The data is untrusted:
parsed as JSON, only embedded, scored and compared.
"""  # noqa: E501

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np
from train import LIBRARY, opened, read

from physrag.dense.commands import LazyReranker
from physrag.lookup.engine import MAX_QUERY_CHARS
from physrag.lookup.keyword import described
from physrag.lookup.ranker import ranked_inputs, signals

DEEP = 1000
DEPTH = int(os.environ.get("RERANK_DEPTH", "100"))


def main(
    store: str, cache: str, repo: str, trees: str, out: str, shard: str, shards: str, *benches: str
) -> None:
    parts = opened(store, cache, repo)
    lookup, told, library = parts["lookup"], parts["told"], parts["library"]
    inputs = ranked_inputs(lookup.index, Path(trees), Path(cache), None)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    spans = lookup.spans(LIBRARY)
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    asked = [(Path(b).stem, q) for b in benches for q in read(Path(b))]
    about, blocks, extra, columns = [], [], [], None
    for bench, q in asked[int(shard) :: int(shards)]:
        query = q["query"].strip()
        grades = {a["name"]: a["grade"] for a in q["answers"]}
        row: dict[str, Any] = {
            "id": q["id"],
            "source": bench,
            "query": query,
            "kind": q.get("bucket") or q.get("kind"),
            "right": [n for n, g in grades.items() if g >= 2],
            "grades": grades,
        }
        if len(query) > MAX_QUERY_CHARS or lookup.exact(query):
            about.append(row | {"mode": "skipped", "rows": [], "names": []})
            continue
        vector = parts["embedder"].embed([query], query=True)
        wide = inputs["large"](query)
        found = lookup.searches(query, library, vector, wide, parts["keyword"][LIBRARY])
        pool = found.pool()
        candidates = lookup.candidates(pool, told, inputs["uses"])
        block = signals(query, found, candidates)
        columns = columns or sorted(block)
        blocks.append(np.column_stack([block[c] for c in columns]))
        first = inputs["ranker"].first(block)
        order = np.argsort(-first, kind="stable")[:DEPTH]
        texts = [described(pool[i], candidates[i].text, told) for i in order]
        about.append(row | {"mode": "words", "rows": pool, "names": [c.name for c in candidates]})
        deep = {
            "bge": [h.row for h in lookup.index.search_spans(vector, DEEP, spans)[0]],
            "qwen": [h.row for h in lookup.index.search_large(wide, DEEP, spans)],
            "keywords": [r for r, _ in found.words[:DEEP]],
        }
        seen = {r for rows in deep.values() for r in rows}
        extra.append(
            {
                "id": q["id"],
                "source": bench,
                "first": first.tolist(),
                "reranked": [pool[i] for i in order],
                "scores": reranker.scores(query, texts),
                **deep,
                "names": {str(r): str(lookup.index.rows[r][4]) for r in seen},
            }
        )
    np.savez(
        folder / f"features-{shard}.npz", columns=np.array(columns or []), x=np.concatenate(blocks)
    )
    for name, rows in ((f"questions-{shard}.jsonl", about), (f"rerank-{shard}.jsonl", extra)):
        with (folder / name).open("w", encoding="utf-8") as file:
            file.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


if __name__ == "__main__":
    main(*sys.argv[1:])
