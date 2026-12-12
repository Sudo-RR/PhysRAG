"""Bounded, outcome-blind CPU feasibility probe of the pinned stronger encoder."""

from __future__ import annotations

# ruff: noqa: E402 -- set CPU limits before NumPy loads
import os

for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_variable] = "2"

import argparse
import time
from pathlib import Path

import numpy as np
from evaluation_common import Corpus, show, write

from physrag.dense import embed
from physrag.dense.models import EmbeddingModel, ModelFile


def descriptor(manifest):
    files = {f["path"]: f for f in manifest["files"]}

    def file(name):
        f = files[name]
        return ModelFile(name, f["bytes"], f["sha256"])

    return EmbeddingModel(
        id="bge-large-en-v1.5",
        repository=manifest["repository"],
        revision=manifest["revision"],
        licence="MIT",
        onnx=file("onnx/model.onnx"),
        tokenizer=file("tokenizer.json"),
        dimensions=1024,
        pooling="cls",
        max_tokens=512,
        pad_token="[PAD]",  # noqa: S106 -- tokenizer padding symbol
        query_prefix=manifest["query_prefix"],
    )


def main():
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    args = parser.parse_args()
    corpus = Corpus(args.assets)
    manifest = json.loads(
        (args.models / "bge-large-en-v1.5/manifest.json").read_text(encoding="utf-8")
    )
    model = descriptor(manifest)
    rows = np.random.default_rng(20261211).choice(len(corpus.names), 16, replace=False).tolist()
    texts = [corpus.index.text(r) for r in rows]
    start = time.perf_counter()
    encoder = embed.load(model, args.models, max_tokens=512, batch_size=1, threads=2)
    load_seconds = time.perf_counter() - start
    encoder.embed(texts[:1])
    start = time.perf_counter()
    vectors = encoder.embed(texts)
    seconds = time.perf_counter() - start
    if vectors.shape != (16, 1024) or not np.isfinite(vectors).all():
        raise RuntimeError("Invalid stronger embeddings")
    result = {
        "model": model.fingerprint(),
        "threads": 2,
        "batch_size": 1,
        "sample_rows": rows,
        "load_seconds": load_seconds,
        "documents": 16,
        "embed_seconds": seconds,
        "documents_per_second": 16 / seconds,
        "norm_range": [
            float(np.linalg.norm(vectors, axis=1).min()),
            float(np.linalg.norm(vectors, axis=1).max()),
        ],
        "note": (
            "Outcome-blind uniform row sample; feasibility only, no retrieval results inspected"
        ),
    }
    write(Path(__file__).resolve().parent / "results/model-probe.json", result)
    show(result)


if __name__ == "__main__":
    main()
