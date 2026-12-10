"""Warm latency and peak memory of LookupService.answer, with or without an overlay or a graph.

usage: python -I latency.py <index store> <cache dir> <repo root> <overlay or -> <count>
  [<graph or ->]
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import statistics
import sys
import time
from pathlib import Path

from physrag.graph.store import load_graph
from physrag.lookup.order import load_order
from physrag.lookup.overlay import load_overlay
from physrag.lookup.quality import load_known_answers
from physrag.lookup.service import LookupService
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


class Counters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.wintypes.DWORD),
        ("PageFaultCount", ctypes.wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def peak_mb() -> float:
    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(Counters),
        ctypes.wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = ctypes.wintypes.BOOL
    if not psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        raise OSError("GetProcessMemoryInfo failed")
    return counters.PeakWorkingSetSize / 2**20


store, cache, repo = (Path(a) for a in sys.argv[1:4])
overlay_arg, count = sys.argv[4], int(sys.argv[5])
registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
overlay = None if overlay_arg == "-" else load_overlay(Path(overlay_arg))
graph_arg = sys.argv[6] if len(sys.argv) > 6 else "-"
started = time.perf_counter()
graph = None if graph_arg == "-" else load_graph(Path(graph_arg))
service = LookupService(
    store,
    order,
    registry.sources,
    verify=False,
    threads=None,
    cache_dir=cache,
    overlay=overlay,
    graph=graph,
)
opened = time.perf_counter() - started
texts = []
for name in ("mathlib-undergrad", "mathlib-overview", "physlib-api-maps"):
    for known in load_known_answers(repo / f"benchmarks/query-sets/{name}.yaml", order):
        if not known.held_out:
            texts.append((known.query, known.maths))
texts = texts[: count + 10]
for text, maths in texts[:10]:
    service.answer(text, mathematics=maths, per_library=10)
times = []
for text, maths in texts[10:]:
    t = time.perf_counter()
    service.answer(text, mathematics=maths, per_library=10)
    times.append((time.perf_counter() - t) * 1000)
times.sort()
p95 = times[int(0.95 * (len(times) - 1))]
show(
    f"overlay={'yes' if overlay else 'no'} graph={'yes' if graph else 'no'} opened in "
    f"{opened:.1f}s; {len(times)} warm queries: "
    f"p50 {statistics.median(times):.0f} ms, p95 {p95:.0f} ms; peak working set {peak_mb():.0f} MB"
)
