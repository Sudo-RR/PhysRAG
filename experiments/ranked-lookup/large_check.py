"""Does PhysRAG's own embedder run Qwen3-Embedding-0.6B as well as llama.cpp did in step 3?

usage: python large_check.py embed <sample.jsonl> <cache dir> <out.npz> <shard> <shards>
       python large_check.py score <sample.jsonl> <cache dir> <parts dir> <queries.jsonl>...

The sample is step 3's (experiments/close-gap): every answer and 8,000 other Mathlib declarations, as JSON lines with each
row's `long` text. Its scores are comparable only with step 3's on the same sample. Texts are untrusted: only embedded.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from physrag.dense.commands import MODELS_CACHE
from physrag.dense.embed import load
from physrag.dense.models import LARGE_MODEL, MODELS


def read(path: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def embedder(cache: str) -> Any:
    model = MODELS[LARGE_MODEL]
    # One text at a time: the 8-bit model scales activations over a whole batch, so a vector
    # would depend on what it was batched with.
    return load(model, Path(cache) / MODELS_CACHE, max_tokens=model.max_tokens, batch_size=1)


def embed(source: str, cache: str, out: str, shard: str, shards: str) -> None:
    mine = read(source)[int(shard) :: int(shards)]
    started = time.perf_counter()
    vectors = embedder(cache).embed([r["long"] for r in mine])
    took = time.perf_counter() - started
    np.savez(out, rows=np.array([r["row"] for r in mine]), long=vectors.astype(np.float16))
    sys.stdout.write(f"{len(mine)} texts in {took:.0f} s: {len(mine) / took:.2f} a second\n")


def score(source: str, cache: str, parts: str, *queries: str) -> None:
    corpus = read(source)
    found = [np.load(p) for p in sorted(Path(parts).rglob("*.npz"))]
    at = {r: i for i, r in enumerate(np.concatenate([p["rows"] for p in found]))}
    matrix = np.concatenate([p["long"] for p in found]).astype(np.float32)
    matrix = matrix[[at[r["row"]] for r in corpus]]
    name = [r["name"] for r in corpus]
    asked = [q for path in queries for q in read(path)]
    vectors = embedder(cache).embed([q["query"] for q in asked], query=True)
    by: dict[str, list[tuple[float, bool]]] = {}
    for q, scores in zip(asked, vectors @ matrix.T, strict=True):
        right = {a["name"] for a in q["answers"] if a["grade"] >= 2}
        top = np.argsort(-scores, kind="stable")[:50]
        place = next((i for i, t in enumerate(top, 1) if name[t] in right), None)
        for group in (q["bucket"], "all"):
            hit = 1 / place if place and place <= 10 else 0.0
            by.setdefault(group, []).append((hit, place is not None))
    for group, values in sorted(by.items()):
        mrr = 100 * sum(v for v, _ in values) / len(values)
        within = 100 * sum(h for _, h in values) / len(values)
        sys.stdout.write(f"{group:20} MRR@10 {mrr:5.1f}  in first 50 {within:5.1f}%\n")


if __name__ == "__main__":
    {"embed": embed, "score": score}[sys.argv[1]](*sys.argv[2:])
