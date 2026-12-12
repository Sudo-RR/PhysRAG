"""Full-V2 independent docstring candidate channel, with exact NumPy search.

Stages: baseline, embed, evaluate. Large vectors remain in --work, outside Git.
"""

from __future__ import annotations

# ruff: noqa: E402 -- set CPU limits before NumPy loads
import os

for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_variable] = "2"

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np
from evaluation_common import (
    Corpus,
    balanced_union,
    digest,
    memory_mb,
    ordered,
    outcome,
    show,
    summarise,
    top,
    write,
)

from physrag.dense import embed
from physrag.dense.commands import LazyReranker
from physrag.dense.models import LOOKUP_MODEL, MODELS
from physrag.lookup.context import ContextEngine

HERE = Path(__file__).resolve().parent
RESULT = HERE / "results/fields"


def initialise(corpus, assets, work):
    engine = ContextEngine(corpus.index)
    rows = []
    for r in range(len(corpus.index.rows)):
        if engine.evidence(r).doc.strip():
            rows.append(r)
    config = {
        "id": "full-v2-docstrings-20261211",
        "sampling_status": "proposed",
        "corpus": "complete eligible V2 index",
        "index_digest": corpus.index.manifest["digest"],
        "index_rows": len(corpus.index.rows),
        "doc_rows": len(rows),
        "model": MODELS[LOOKUP_MODEL].fingerprint(),
        "max_tokens": 512,
        "threads": 2,
        "batch_size": 1,
        "tuning_vector_sha256": digest(assets / "vectors/tuning-vectors.npy"),
        "external_sha256": digest(corpus.external_path) if corpus.external else None,
        "candidate_depths": [50, 100, 200],
        "methods": {
            "A": "combined representation, cosine candidates then existing namespace ordering",
            "B": "docstrings only; rows without docstrings have no vector",
            "C": (
                "balanced deduplicated A/B candidate union at the same total K "
                "budget; combined-score namespace ordering"
            ),
            "D": (
                "raw maximum cosine across combined/docstring channels, full-corpus "
                "search, namespace ordering"
            ),
            "E": (
                "C union of 200 candidates, every candidate cross-encoded on 24 "
                "hash-selected tuning queries"
            ),
        },
        "rerank_queries": [
            q["id"]
            for q in sorted(
                corpus.tuning,
                key=lambda q: hashlib.sha256(("ce24:" + q["id"]).encode()).hexdigest(),
            )[:24]
        ],
        "bootstrap": {"resamples": 2000, "seed": 20261211, "external_cluster": "target"},
    }
    path = HERE / "field-config.json"
    if path.exists():
        if json.loads(path.read_text(encoding="utf-8")) != config:
            raise RuntimeError("Field config changed")
    else:
        write(path, config)
    work.mkdir(parents=True, exist_ok=True)
    np.save(work / "doc-rows.npy", np.array(rows, dtype=np.int64), allow_pickle=False)
    return engine, rows, config


def record(q, available):
    return {**q, "answerable": bool(set(q["answers"]) & available[q["library"]]), "methods": {}}


def baseline(corpus, assets):
    records = []
    available = {lib: {corpus.names[r] for r in rows} for lib, rows in corpus.lib_rows.items()}
    for i, q in enumerate(corpus.tuning):
        rows = corpus.lib_rows[q["library"]]
        scores = np.asarray(corpus.index.vectors[rows] @ corpus.query_vectors[i])
        raw = top(rows, scores)
        mapping = np.empty(len(corpus.names), dtype=np.float32)
        mapping[rows] = scores
        r = record(q, available)
        r["methods"]["A"] = outcome(corpus, q, raw, ordered(corpus, raw, mapping))
        records.append(r)
    result = summarise(records, ["A"])
    m = result["tuning:all"]["metrics"]["A"]
    count = round(m["recall@200"] * len(records))
    matched = round(m["mrr@10"], 4) == 0.4794 and count == 799
    write(
        RESULT / "baseline.json",
        {
            "index_digest": corpus.index.manifest["digest"],
            "queries": records,
            "summary": result,
            "reference": {"mrr10": 0.4794, "candidate_hits_200": 799},
            "reproduced": matched,
            "query_vectors_sha256": digest(assets / "vectors/tuning-vectors.npy"),
        },
    )
    show({"baseline": m, "reproduced": matched})
    if not matched:
        raise RuntimeError("V2 reference baseline not reproduced; stop before embedding")


def embed_docs(corpus, assets, work):
    gate = json.loads((RESULT / "baseline.json").read_text(encoding="utf-8"))
    if not gate["reproduced"]:
        raise RuntimeError("Baseline gate not passed")
    engine, rows, config = initialise(corpus, assets, work)
    progress_path = work / "doc-progress.json"
    progress = (
        json.loads(progress_path.read_text())
        if progress_path.exists()
        else {"completed": 0, "seconds": 0, "at_token_limit": 0}
    )
    if progress["completed"] == len(rows) and (RESULT / "embedding.json").exists():
        show("Docstring embeddings already complete; preserving them")
        return
    vectors = np.lib.format.open_memmap(
        work / "doc-vectors.npy",
        mode="r+" if (work / "doc-vectors.npy").exists() else "w+",
        dtype=np.float32,
        shape=(len(rows), 384),
    )
    model = embed.load(
        MODELS[LOOKUP_MODEL], assets / "cache/models", max_tokens=512, batch_size=1, threads=2
    )
    start = time.perf_counter()
    initial = progress["completed"]
    at_limit = progress["at_token_limit"]
    for offset in range(initial, len(rows), 256):
        end = min(offset + 256, len(rows))
        texts = [engine.evidence(r).doc.strip() for r in rows[offset:end]]
        at_limit += sum(len(model._tokenizer.encode(text).ids) >= 512 for text in texts)
        model.embed(texts, out=vectors[offset:end])
        vectors.flush()
        current = {
            "completed": end,
            "seconds": progress["seconds"] + time.perf_counter() - start,
            "at_token_limit": at_limit,
        }
        write(progress_path, current)
        if offset == initial or end % 4096 < 256 or end == len(rows):
            show({"documents": end, "total": len(rows), "seconds": round(current["seconds"], 1)})
    write(
        RESULT / "embedding.json",
        dict(
            config=config,
            **current,
            rows_sha256=digest(work / "doc-rows.npy"),
            vectors_sha256=digest(work / "doc-vectors.npy"),
            additional_storage_bytes=(work / "doc-rows.npy").stat().st_size
            + (work / "doc-vectors.npy").stat().st_size,
        ),
    )


def evaluate(corpus, assets, work):
    evaluation_start = time.perf_counter()
    query_log = RESULT / "queries.jsonl"
    if query_log.exists():
        raise RuntimeError("Preserve the existing evaluation log; use a new experiment for reruns")
    config = json.loads((HERE / "field-config.json").read_text(encoding="utf-8"))
    progress = json.loads((work / "doc-progress.json").read_text())
    docrows = np.load(work / "doc-rows.npy")
    docvectors = np.load(work / "doc-vectors.npy", mmap_mode="r")
    if progress["completed"] != len(docrows):
        raise RuntimeError("Docstring channel incomplete")
    model = embed.load(
        MODELS[LOOKUP_MODEL], assets / "cache/models", max_tokens=512, batch_size=1, threads=2
    )
    ext_vectors = (
        model.embed([q["query"] for q in corpus.external], query=True)
        if corpus.external
        else np.empty((0, 384), np.float32)
    )
    qvectors = np.concatenate([corpus.query_vectors, ext_vectors])
    queries = corpus.tuning + corpus.external
    positions = np.full(len(corpus.names), -1, dtype=np.int64)
    positions[docrows] = np.arange(len(docrows))
    available = {lib: {corpus.names[r] for r in rows} for lib, rows in corpus.lib_rows.items()}
    doc_available = {
        lib: {corpus.names[r] for r in rows if positions[r] >= 0}
        for lib, rows in corpus.lib_rows.items()
    }
    matrices = {
        lib: (
            rows,
            np.asarray(corpus.index.vectors[rows]),
            rows[positions[rows] >= 0],
            np.asarray(docvectors[positions[rows[positions[rows] >= 0]]]),
        )
        for lib, rows in corpus.lib_rows.items()
    }
    reranker = LazyReranker(threads=2, cache_dir=assets / "cache")
    records = []
    latency = {m: [] for m in "ABCD"}
    rerank_times = []
    for i, q in enumerate(queries):
        rows, combined, drows, docs = matrices[q["library"]]
        vector = qvectors[i]
        t = time.perf_counter()
        a = combined @ vector
        araw = top(rows, a)
        latency["A"].append(time.perf_counter() - t)
        t = time.perf_counter()
        b = docs @ vector
        braw = top(drows, b)
        latency["B"].append(time.perf_counter() - t)
        amap = np.empty(len(corpus.names), dtype=np.float32)
        amap[rows] = a
        bmap = np.full(len(corpus.names), -np.inf, dtype=np.float32)
        bmap[drows] = b
        t = time.perf_counter()
        craw = balanced_union(araw, braw, 200)
        latency["C"].append(latency["A"][-1] + latency["B"][-1] + time.perf_counter() - t)
        t = time.perf_counter()
        maximum = a.copy()
        local = np.searchsorted(rows, drows)
        maximum[local] = np.maximum(maximum[local], b)
        draw = top(rows, maximum)
        latency["D"].append(latency["A"][-1] + latency["B"][-1] + time.perf_counter() - t)
        dmap = np.empty(len(corpus.names), dtype=np.float32)
        dmap[rows] = maximum
        r = record(q, available)
        r["doc_answerable"] = bool(set(q["answers"]) & doc_available[q["library"]])
        for method, candidates, scores in [
            ("A", araw, amap),
            ("B", braw, bmap),
            ("C", craw, amap),
            ("D", draw, dmap),
        ]:
            r["methods"][method] = outcome(
                corpus, q, candidates, ordered(corpus, candidates, scores)
            )
        unlimited = set(araw) | set(braw)
        r["uncapped_union_candidates"] = len(unlimited)
        r["uncapped_union_recall_at_200_per_channel"] = any(
            corpus.names[x] in set(q["answers"]) for x in unlimited
        )
        if q["id"] in config["rerank_queries"]:
            pool = ordered(corpus, craw, amap)
            texts = [corpus.index.text(x) for x in pool]
            t = time.perf_counter()
            scores = reranker.scores(q["query"], texts)
            rerank_times.append(time.perf_counter() - t)
            ranked = [pool[j] for j in sorted(range(len(pool)), key=lambda j: -scores[j])]
            r["methods"]["E"] = outcome(corpus, q, craw, ranked)
            r["rerank_seconds"] = rerank_times[-1]
            show({"reranked": len(rerank_times), "query": q["id"], "seconds": rerank_times[-1]})
        records.append(r)
        with query_log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(r, ensure_ascii=False) + "\n")
        if i % 100 == 0:
            show({"queries": i + 1, "total": len(queries), "reranked": len(rerank_times)})
    summaries = summarise(records, list("ABCDE"))
    baseline_result = json.loads((RESULT / "baseline.json").read_text(encoding="utf-8"))
    if (
        summaries["tuning:all"]["metrics"]["A"]
        != baseline_result["summary"]["tuning:all"]["metrics"]["A"]
    ):
        raise RuntimeError("Final combined-channel baseline differs from the pre-embedding gate")
    rerank_subset = [r for r in records if "E" in r["methods"]]
    result = {
        "config": config,
        "queries": records,
        "summary": summaries,
        "rerank_subset_summary": summarise(rerank_subset, list("ABCDE")),
        "covered_summary": summarise([r for r in records if r["answerable"]], list("ABCDE")),
        "latency_seconds": {
            m: {"median": float(np.median(v[10:])), "p95": float(np.quantile(v[10:], 0.95))}
            for m, v in latency.items()
        },
        "rerank_seconds": rerank_times,
        "candidate_search_samples_seconds": latency,
        "doc_vectors_sha256": digest(work / "doc-vectors.npy"),
        "evaluation_seconds": time.perf_counter() - evaluation_start,
        "process_memory": memory_mb(),
    }
    write(RESULT / "evaluation.json", result)
    show(summaries["tuning:all"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--stage", choices=["baseline", "embed", "evaluate"], required=True)
    args = parser.parse_args()
    corpus = Corpus(args.assets)
    RESULT.mkdir(parents=True, exist_ok=True)
    if args.stage == "baseline":
        baseline(corpus, args.assets)
    elif args.stage == "embed":
        embed_docs(corpus, args.assets, args.work)
    else:
        evaluate(corpus, args.assets, args.work)


if __name__ == "__main__":
    main()
