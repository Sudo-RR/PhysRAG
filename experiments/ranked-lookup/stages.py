"""Where the ranked lookup loses each answer (README.md, "Stages")

usage: python stages.py <store> <cache dir> <repo root> <trees dir> <out.jsonl> <shard> <shards> <bench.jsonl>...

For each query, the place of its best right answer in Mathlib: in each search alone, deep (bge-small and Qwen to 1,000,
keywords to 1,000); in the pool; in the first trees' order; among the CHOSEN under the reranker alone; and in the final
order. Places count from 1; null means not reached. The data is untrusted: parsed as JSON, only embedded and compared.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from train import LIBRARY, opened, read

from physrag.dense.commands import LazyReranker
from physrag.lookup.engine import MAX_QUERY_CHARS
from physrag.lookup.keyword import described
from physrag.lookup.ranker import CHOSEN, ranked_inputs, second_signals, signals

DEEP = 1000


def place(rows: list[int], right: set[int]) -> int | None:
    return next((at for at, row in enumerate(rows, 1) if row in right), None)


def main(
    store: str, cache: str, repo: str, trees: str, out: str, shard: str, shards: str, *benches: str
) -> None:
    parts = opened(store, cache, repo)
    lookup, told, library = parts["lookup"], parts["told"], parts["library"]
    inputs = ranked_inputs(lookup.index, Path(trees), Path(cache), None)
    ranker = inputs["ranker"]
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    spans = lookup.spans(LIBRARY)
    rows_of: dict[str, list[int]] = {}
    for low, high in spans:
        for r in range(low, high):
            rows_of.setdefault(str(lookup.index.rows[r][4]), []).append(r)
    asked = [(Path(b).stem, q) for b in benches for q in read(Path(b))]
    with Path(out).open("w", encoding="utf-8") as file:
        for bench, q in asked[int(shard) :: int(shards)]:
            query = q["query"].strip()
            right = {r for a in q["answers"] if a["grade"] >= 2 for r in rows_of.get(a["name"], [])}
            row: dict[str, Any] = {
                "set": bench,
                "id": q["id"],
                "kind": q.get("bucket") or q.get("kind"),
            }
            if not right or len(query) > MAX_QUERY_CHARS or lookup.exact(query):
                file.write(json.dumps(row | {"skipped": True}) + "\n")
                continue
            vector = parts["embedder"].embed([query], query=True)
            wide = inputs["large"](query)
            found = lookup.searches(query, library, vector, wide, parts["keyword"][LIBRARY])
            pool = found.pool()
            candidates = lookup.candidates(pool, told, inputs["uses"])
            first = signals(query, found, candidates)
            scores = ranker.first(first)
            order = np.argsort(-scores, kind="stable")
            chosen = order[:CHOSEN]
            texts = [described(pool[i], candidates[i].text, told) for i in chosen]
            read_ = reranker.scores(query, texts)
            by_reranker = chosen[np.argsort(-np.asarray(read_), kind="stable")]
            second = second_signals({k: v[chosen] for k, v in first.items()}, scores[chosen], read_)
            final = chosen[np.argsort(-ranker.last(second), kind="stable")]
            row |= {
                "bge": place(
                    [h.row for h in lookup.index.search_spans(vector, DEEP, spans)[0]], right
                ),
                "qwen": place([h.row for h in lookup.index.search_large(wide, DEEP, spans)], right),
                "keywords": place([r for r, _ in found.words], right),
                "pool": place(pool, right),
                "pool_size": len(pool),
                "first": place([pool[i] for i in order], right),
                "reranker": place([pool[i] for i in by_reranker], right),
                "final": place([pool[i] for i in [*final, *order[CHOSEN:]]], right),
            }
            file.write(json.dumps(row) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
