"""Shared exact-search metrics and provenance for the final CPU experiments."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "2"

# ruff: noqa: E402 -- constrain BLAS before importing NumPy
import numpy as np

from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import Lookup, namespace_first
from physrag.lookup.oracle import libraries_of_rows
from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry

ROOT = Path(__file__).resolve().parents[2]
FILES = [
    "known-answers",
    "mathlib-100",
    "mathlib-1000",
    "mathlib-undergrad",
    "mathlib-overview",
    "physlib-api-maps",
]
STYLES = ("q1a_lean", "q1b_latex", "q1c_natural", "q2_slogan", "q3_nickname", "q4_special_case")


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(path):
    with path.open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def show(value):
    sys.stdout.write(str(value) + "\n")
    sys.stdout.flush()


def memory_mb():
    if sys.platform != "win32":
        import resource

        return {
            "peak_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
            "working_mb": None,
        }
    import ctypes
    import ctypes.wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.wintypes.DWORD), ("PageFaultCount", ctypes.wintypes.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            )
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
    kernel.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        ctypes.wintypes.HANDLE,
        ctypes.POINTER(Counters),
        ctypes.wintypes.DWORD,
    ]
    if not psapi.GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        raise OSError("Cannot read process memory")
    return {
        "peak_mb": counters.PeakWorkingSetSize / 2**20,
        "working_mb": counters.WorkingSetSize / 2**20,
    }


class Corpus:
    def __init__(self, assets):
        registry = load_registry(ROOT / "config/sources.yaml")
        self.order = load_order(ROOT / "config/lookup.yaml", registry)
        self.index = DenseIndex(live_index(assets / "v2-index"), verify=True)
        self.names = [str(r[4]) for r in self.index.rows]
        self.libraries = np.array(
            libraries_of_rows(Lookup(self.index, self.order, registry.sources))
        )
        self.lib_rows = {
            lib: np.flatnonzero(self.libraries == lib) for lib in sorted(set(self.libraries) - {""})
        }
        self.tuning = []
        for file in FILES:
            path = ROOT / (
                "benchmarks/known-answers.yaml"
                if file == "known-answers"
                else f"benchmarks/query-sets/{file}.yaml"
            )
            for q in load_known_answers(path, self.order):
                if not q.held_out:
                    self.tuning.append(
                        {
                            "id": q.id,
                            "unit": q.id,
                            "file": file,
                            "query": q.query,
                            "library": q.library,
                            "answers": list(q.answers),
                            "split": "tuning",
                        }
                    )
        self.query_vectors = np.load(assets / "vectors/tuning-vectors.npy")
        if self.query_vectors.shape != (len(self.tuning), 384):
            raise RuntimeError("Cached tuning vector shape mismatch")
        self.external = []
        data = assets / "mathlibqr-94f4888cbaf9/MathlibQR.json"
        if data.exists():
            for item in json.loads(data.read_text(encoding="utf-8")):
                for style in STYLES:
                    if item[style]:
                        self.external.append(
                            {
                                "id": f"mathlibqr:{item['id']}:{style}",
                                "unit": item["full_name"],
                                "file": style,
                                "query": str(item[style]),
                                "library": "mathlib",
                                "answers": [item["full_name"]],
                                "split": "external",
                            }
                        )
        self.external_path = data


def top(rows, scores, k=200):
    if not len(rows):
        return []
    k = min(k, len(rows))
    indices = np.argpartition(-scores, k - 1)[:k]
    indices = indices[np.lexsort((rows[indices], -scores[indices]))]
    return [int(rows[i]) for i in indices]


def balanced_union(left, right, limit):
    result = []
    seen = set()
    for i in range(max(len(left), len(right))):
        for channel in (left, right):
            if i < len(channel) and channel[i] not in seen:
                seen.add(channel[i])
                result.append(channel[i])
                if len(result) == limit:
                    return result
    return result


def ordered(corpus, rows, score):
    hits = [Hit(r, float(score[r])) for r in rows]
    return [h.row for h in namespace_first(hits, corpus.names.__getitem__, 200)]


def outcome(corpus, query, candidates, ranking):
    answers = set(query["answers"])
    rank = next((i for i, r in enumerate(ranking, 1) if corpus.names[r] in answers), None)
    return dict(
        rank=rank,
        rr10=1 / rank if rank is not None and rank <= 10 else 0,
        **{f"hit@{k}": rank is not None and rank <= k for k in (1, 5, 10)},
        **{
            f"recall@{k}": any(corpus.names[r] in answers for r in candidates[:k])
            for k in (50, 100, 200)
        },
        candidate_count=len(candidates),
    )


def metrics(records, method):
    selected = [r for r in records if method in r["methods"]]
    if not selected:
        return None
    n = len(selected)
    return {
        "queries": n,
        "corpus_answerable": sum(r["answerable"] for r in selected),
        "mrr@10": sum(r["methods"][method]["rr10"] for r in selected) / n,
        **{
            key: sum(r["methods"][method][key] for r in selected) / n
            for key in ("hit@1", "hit@5", "hit@10", "recall@50", "recall@100", "recall@200")
        },
    }


def interval(records, method, metric="rr10", base="A"):
    rows = [r for r in records if method in r["methods"] and base in r["methods"]]
    if not rows:
        return None
    units = {}
    values = []
    for r in rows:
        delta = float(r["methods"][method][metric]) - float(r["methods"][base][metric])
        values.append(delta)
        units.setdefault(r["unit"], []).append(delta)
    sums = np.array([sum(v) for v in units.values()])
    counts = np.array([len(v) for v in units.values()])
    rng = np.random.default_rng(20261211)
    draws = rng.integers(0, len(units), (2000, len(units)))
    changes = sums[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return {
        "change": float(np.mean(values)),
        "ci95": np.quantile(changes, [0.025, 0.975]).tolist(),
        "improved": sum(v > 0 for v in values),
        "worsened": sum(v < 0 for v in values),
        "units": len(units),
        "queries": len(rows),
        "resamples": 2000,
        "cluster": "target" if rows[0]["split"] == "external" else "query",
    }


def summarise(records, methods):
    groups = {}
    for split in sorted({r["split"] for r in records}):
        selected = [r for r in records if r["split"] == split]
        groups[split + ":all"] = selected
        for file in sorted({r["file"] for r in selected}):
            groups[split + ":" + file] = [r for r in selected if r["file"] == file]
    summaries = {}
    for name, group in groups.items():
        summaries[name] = {
            "metrics": {m: metrics(group, m) for m in methods},
            "paired": {
                m: {key: interval(group, m, key) for key in ("rr10", "recall@200")}
                for m in methods
                if m != "A"
            },
            "recovered": {
                m: [
                    r["id"]
                    for r in group
                    if m in r["methods"]
                    and not r["methods"]["A"]["recall@200"]
                    and r["methods"][m]["recall@200"]
                ]
                for m in methods
                if m != "A"
            },
        }
    return summaries
