"""PhysRAG's lookup on LeanExplore Bench's development queries (README.md).

usage: python bench.py run <index store> <cache dir> <repo root> <development.jsonl> <out.jsonl> <shard> <shards>
       python bench.py report <development.jsonl> <run.jsonl>...

The queries are untrusted data: they are parsed as JSON, and their strings are only embedded and compared.
"""  # noqa: E501

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

DEPTH = 50
RESAMPLES = 10_000


def say(*parts: object) -> None:
    sys.stdout.write(" ".join(str(part) for part in parts) + "\n")


def load(path: str) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines]


def run(store: str, cache: str, repo: str, queries: str, out: str, shard: str, shards: str) -> None:
    from physrag.dense.commands import LazyReranker, index_model, query_embedder
    from physrag.dense.index import DenseIndex
    from physrag.dense.store import live_index
    from physrag.lookup.engine import RERANK_DEPTH, Lookup, reranked
    from physrag.lookup.order import load_order
    from physrag.registry.loader import load_registry

    root = Path(repo)
    registry = load_registry(root / "config/sources.yaml")
    index = DenseIndex(live_index(Path(store)), verify=True)
    lookup = Lookup(index, load_order(root / "config/lookup.yaml", registry), registry.sources)
    embedder = query_embedder(index, index_model(index), threads=None, cache_dir=Path(cache))
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    held = {
        str(index.rows[r][4]) for low, high in lookup.spans("mathlib") for r in range(low, high)
    }
    pins = {source["source"]: source["commit"] for source in index.manifest["corpus"]}
    say("index", index.manifest["digest"], "corpus", pins, "Mathlib names", len(held))
    with Path(out).open("w", encoding="utf-8") as file:
        for query in load(queries)[int(shard) :: int(shards)]:
            text = query["query"].strip()
            answer = lookup.find(
                text,
                mathematics=True,
                per_library=DEPTH,
                embed=lambda words: embedder.embed([words], query=True),
            )
            hits = list(next(g.hits for g in answer.groups if g.library.id == "mathlib"))
            again = hits
            if answer.mode == "words":
                head = hits[:RERANK_DEPTH]
                scores = reranker.scores(text, [index.text(hit.row) for hit in head])
                again = reranked(head, scores) + hits[RERANK_DEPTH:]
            row = {
                "id": query["id"],
                "mode": answer.mode,
                "held": any(a["grade"] >= 2 and a["name"] in held for a in query["answers"]),
                "standard": [str(index.rows[hit.row][4]) for hit in hits],
                "rerank": [str(index.rows[hit.row][4]) for hit in again],
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def rank(query: dict[str, Any], names: list[str]) -> int | None:
    """Where the first correct answer is, from 1. A name the index holds twice counts once."""
    right = {a["name"] for a in query["answers"] if a["grade"] >= 2}
    return next((n for n, name in enumerate(dict.fromkeys(names), 1) if name in right), None)


def interval(buckets: list[list[float]]) -> str:
    """The 95% interval of the mean of the buckets' means."""
    draw = random.Random(20261226)  # noqa: S311
    means = sorted(
        mean(sum(draw.choices(b, k=len(b))) / len(b) for b in buckets) for _ in range(RESAMPLES)
    )
    return f"{100 * means[RESAMPLES // 40]:.1f} to {100 * means[-RESAMPLES // 40]:.1f}"


def report(queries: str, *runs: str) -> None:
    asked = load(queries)
    names = sorted({q["bucket"] for q in asked})
    systems: dict[str, dict[str, list[str]]] = {}
    for path in runs:
        rows = load(path)
        if "standard" in rows[0]:
            say(
                "queries with an answer in the index:",
                sum(r["held"] for r in rows),
                "of",
                len(rows),
            )
            say("answered by exact name:", sum(r["mode"] == "exact" for r in rows))
            for arm in ("standard", "rerank"):
                systems[f"PhysRAG {arm}"] = {r["id"]: r[arm] for r in rows}
        else:
            systems[Path(path).stem] = {r["id"]: r["documents"] for r in rows}
    say("| system | score | 95% |", " | ".join(names), "| S@1 | S@10 | S@50 |")
    reciprocal: dict[str, list[list[float]]] = {}
    for system, found in systems.items():
        ranks: dict[str, list[int | None]] = defaultdict(list)
        forms: dict[str, list[float]] = defaultdict(list)
        for q in asked:
            place = rank(q, found.get(q["id"], []))
            ranks[q["bucket"]].append(place)
            forms[q["form"]].append(1 / place if place and place <= 10 else 0.0)
        rr = [[1 / r if r and r <= 10 else 0.0 for r in ranks[name]] for name in names]
        reciprocal[system] = rr
        cells = " | ".join(f"{100 * mean(b):.1f}" for b in rr)
        within = " | ".join(
            f"{100 * mean(mean(bool(r and r <= k) for r in ranks[name]) for name in names):.1f}"
            for k in (1, 10, 50)
        )
        say(f"| {system} | {100 * mean(map(mean, rr)):.1f} | {interval(rr)} | {cells} | {within} |")
        say("   ", {form: round(100 * mean(v), 1) for form, v in sorted(forms.items())})
    ours = reciprocal["PhysRAG standard"]
    for system, rr in reciprocal.items():
        if rr is not ours:
            gap = [
                [b - a for a, b in zip(x, y, strict=True)] for x, y in zip(ours, rr, strict=True)
            ]
            say(
                f"{system} minus PhysRAG standard: {100 * mean(map(mean, gap)):+.1f} "
                f"({interval(gap)})"
            )


if __name__ == "__main__":
    {"run": run, "report": report}[sys.argv[1]](*sys.argv[2:])
