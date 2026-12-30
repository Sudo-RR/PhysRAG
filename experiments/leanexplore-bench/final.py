"""The shipped lookup on LeanExplore Bench, for the one run on its test split (README.md, final run)

usage: python final.py run <store> <cache dir> <repo root> <queries.jsonl> <out.jsonl> <shard> <shards> [<at most>]
       python final.py same <earlier run.jsonl> <its arm> <run.jsonl>...

`same` stops the workflow unless every query's hits equal those of an earlier run.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from bench import load, say
from descriptions import embedder_for, open_lookup

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.engine import MAX_QUERY_CHARS
from physrag.lookup.keyword import DEPTH, keyword_indexes


def run(
    store: str,
    cache: str,
    repo: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
    most: str = "",
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    keyword = keyword_indexes(lookup, told)
    embedder = embedder_for(lookup, cache)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    spans = lookup.spans("mathlib")
    held = {str(index.rows[row][4]) for low, high in spans for row in range(low, high)}
    say("index", index.manifest["digest"], index.manifest["extraction"])
    with Path(out).open("w", encoding="utf-8") as file:
        for query in load(queries)[int(shard) :: int(shards)][: int(most) if most else None]:
            text, started = query["query"].strip(), time.perf_counter()
            mode, names = "refused", []
            if len(text) <= MAX_QUERY_CHARS:  # the lookup refuses a longer one: a miss
                answer = lookup.find(
                    text,
                    mathematics=True,
                    per_library=DEPTH,
                    embed=lambda q: embedder.embed([q], query=True),
                    rerank=reranker,
                    keyword=keyword,
                    descriptions=told,
                )
                group = next(g for g in answer.groups if g.library.id == "mathlib")
                mode, names = answer.mode, [str(index.rows[hit.row][4]) for hit in group.hits]
            row = {
                "id": query["id"],
                "mode": mode,
                "held": any(a["grade"] >= 2 and a["name"] in held for a in query["answers"]),
                "pairs": 1,  # bench.py divides by it; here the seconds are for a whole query
                "seconds": round(time.perf_counter() - started, 2),
                "arms": {"shipped": names},
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def same(earlier: str, arm: str, *runs: str) -> None:
    before = {row["id"]: row["arms"][arm] for row in load(earlier)}
    rows = [row for run in runs for row in load(run)]
    differ = [row["id"] for row in rows if row["arms"]["shipped"] != before[row["id"]]]
    say("the same hits for", len(rows) - len(differ), "of", len(rows), "queries")
    if differ or not rows:
        raise SystemExit("this isn't the system that was measured on the development queries")


if __name__ == "__main__":
    {"run": run, "same": same}[sys.argv[1]](*sys.argv[2:])
