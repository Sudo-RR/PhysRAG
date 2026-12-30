"""Time `--combined` and the ranked lookup on one machine, and measure memory and sizes (README.md, "CPU cost")

usage: python speed.py <store> <cache dir> <repo root> <trees dir> <bench.jsonl> <count> <out.json>

Answers the first <count> queries of <bench.jsonl> with each lookup as `physrag lookup` does (all three libraries,
five hits each), after one warm-up query, and reports the median and 95th-percentile seconds, the time to open
everything, the peak resident memory, and the size of each index file and model.
"""  # noqa: E501

from __future__ import annotations

import json
import resource
import sys
import time
from pathlib import Path
from typing import Any

from train import opened, read

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.lookup.keyword import DEPTH
from physrag.lookup.ranker import ranked_inputs


def peak_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def sizes(folder: Path) -> dict[str, float]:
    return {
        str(p.relative_to(folder)): round(p.stat().st_size / 2**20, 1)
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def main(store: str, cache: str, repo: str, trees: str, bench: str, count: str, out: str) -> None:
    started = time.perf_counter()
    parts = opened(store, cache, repo)
    lookup = parts["lookup"]
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    opened_combined = time.perf_counter() - started
    memory_combined = peak_mb()
    started = time.perf_counter()
    inputs = ranked_inputs(lookup.index, Path(trees), Path(cache), None)
    opened_ranked = time.perf_counter() - started
    queries = [q["query"].strip() for q in read(Path(bench))][: int(count) + 1]
    report: dict[str, Any] = {"queries": len(queries) - 1}
    for arm, extra in (("combined", {}), ("ranked", inputs)):
        seconds = []
        for i, query in enumerate(queries):
            start = time.perf_counter()
            lookup.find(
                query,
                mathematics=True,
                per_library=DEPTH,
                embed=lambda t: parts["embedder"].embed([t], query=True),
                rerank=reranker,
                keyword=parts["keyword"],
                descriptions=parts["told"],
                **extra,
            )
            if i:  # the first is a warm-up
                seconds.append(time.perf_counter() - start)
        seconds.sort()
        report[arm] = {
            "median_seconds": round(seconds[len(seconds) // 2], 2),
            "p95_seconds": round(seconds[int(len(seconds) * 0.95)], 2),
        }
    report["open_seconds"] = {
        "combined": round(opened_combined, 1),
        "ranked extra": round(opened_ranked, 1),
    }
    report["peak_memory_mb"] = {"combined opened": memory_combined, "after both": peak_mb()}
    report["index_mb"] = sizes(Path(store))
    report["models_mb"] = sizes(Path(cache) / MODELS_CACHE)
    report["trees_mb"] = sizes(Path(trees))
    Path(out).write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report, indent=1))  # noqa: T201


if __name__ == "__main__":
    main(*sys.argv[1:])
