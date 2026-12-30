"""How much memory each search takes, as `physrag mcp` and `serve` keep it open (README.md, "Memory")

usage: python memory.py <store> <cache dir> <trees dir> <bench.jsonl> <count> <out.json>

Each search (plain, rerank, combined, ranked) runs in a fresh process: it opens a LookupService as the servers do,
then answers the first <count> queries of <bench.jsonl> (all three libraries, the default hits). A thread reads
/proc/self/status every 0.1 s. Reported, in MB, at each stage: the peak of RssAnon, memory only this process holds,
which the system cannot reclaim; of RssFile, pages of files read from disk, such as the memory-mapped vectors, which
the system can drop and read again; and VmHWM, the peak of the two together. Linux only.
"""  # noqa: E501

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

SEARCHES = ("plain", "rerank", "combined", "ranked")


def status() -> dict[str, float]:
    found = {}
    for line in Path("/proc/self/status").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in ("RssAnon", "RssFile", "VmHWM"):
            found[key] = int(value.split()[0]) / 1024
    return found


class Peaks:
    """The peak of each figure since the last reading."""

    def __init__(self) -> None:
        self.peak: dict[str, float] = {}
        self.stop = threading.Event()
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self) -> None:
        while not self.stop.is_set():
            for key, value in status().items():
                self.peak[key] = max(self.peak.get(key, 0.0), value)
            time.sleep(0.1)

    def read(self) -> dict[str, float]:
        for key, value in status().items():
            self.peak[key] = max(self.peak.get(key, 0.0), value)
        return {key: round(value) for key, value in sorted(self.peak.items())}


def one(search: str, store: str, cache: str, trees: str, bench: str, count: str) -> None:
    peaks = Peaks()
    stages: dict[str, Any] = {"started": peaks.read()}
    from physrag.lookup.order import load_order
    from physrag.lookup.service import LookupService
    from physrag.registry.loader import load_registry

    registry = load_registry(Path("config/sources.yaml"))
    order = load_order(Path("config/lookup.yaml"), registry)
    started = time.perf_counter()
    service = LookupService(
        Path(store),
        order,
        registry.sources,
        verify=False,
        threads=None,
        cache_dir=Path(cache),
        rerank=search == "rerank",
        combined=search == "combined",
        ranked=Path(trees) if search == "ranked" else None,
    )
    stages["opened"] = {**peaks.read(), "seconds": round(time.perf_counter() - started, 1)}
    rows = [json.loads(line) for line in Path(bench).read_text(encoding="utf-8").splitlines()]
    queries = [row["query"].strip() for row in rows][: int(count)]
    started = time.perf_counter()
    service.answer(queries[0], mathematics=False, per_library=None)
    stages["first answer"] = {**peaks.read(), "seconds": round(time.perf_counter() - started, 1)}
    started = time.perf_counter()
    for query in queries[1:]:
        service.answer(query, mathematics=False, per_library=None)
    stages[f"after {len(queries)} answers"] = {
        **peaks.read(),
        "seconds a query": round((time.perf_counter() - started) / max(1, len(queries) - 1), 1),
    }
    print(json.dumps({"search": search, "stages": stages}))  # noqa: T201


def main(store: str, cache: str, trees: str, bench: str, count: str, out: str) -> None:
    report = []
    for search in SEARCHES:
        done = subprocess.run(  # noqa: S603
            [sys.executable, __file__, "one", search, store, cache, trees, bench, count],
            check=True,
            capture_output=True,
            text=True,
        )
        report.append(json.loads(done.stdout.strip().splitlines()[-1]))
        print(json.dumps(report[-1], indent=1), flush=True)  # noqa: T201
    Path(out).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1] == "one":
        one(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
