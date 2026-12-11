"""Outcome-blind source/kind subset: existing small versus verified large encoder.

Stages prepare/embed/evaluate. Inputs, query formats and identities are sealed before
retrieval outcomes. This is a subset control, never full-library performance.
"""

from __future__ import annotations

# ruff: noqa: E402 -- configure CPU limits before NumPy loads
import os

for _variable in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_variable] = "2"

import argparse
import hashlib
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from encoder_probe import descriptor
from evaluation_common import (
    Corpus,
    digest,
    memory_mb,
    ordered,
    outcome,
    show,
    summarise,
    top,
    write,
)
from tokenizers import Tokenizer

from physrag.dense import embed
from physrag.dense.models import LOOKUP_MODEL, MODELS

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "model-config.json"
RESULT = HERE / "results/model"


def prepare(corpus, models, work):
    manifest = json.loads((models / "bge-large-en-v1.5/manifest.json").read_text(encoding="utf-8"))
    model = descriptor(manifest)
    strata = defaultdict(list)
    for row, record in enumerate(corpus.index.rows):
        strata[(record[0], record[3])].append(row)
    selected = []
    coverage = {}
    for (source, kind), rows in sorted(strata.items()):
        ranked = sorted(
            rows,
            key=lambda r: hashlib.sha256(
                ("model-20261211:" + json.dumps(corpus.index.rows[r], ensure_ascii=False)).encode()
            ).hexdigest(),
        )
        chosen = ranked[:256]
        selected.extend(chosen)
        coverage[source + ":" + kind] = {"eligible": len(rows), "selected": len(chosen)}
    selected.sort()
    texts = [corpus.index.text(r) for r in selected]
    config = {
        "id": "strong-encoder-subset-20261211",
        "sampling_status": "proposed",
        "corpus_selection": (
            "Up to 256 declarations per source/kind stratum, ordered by "
            "SHA256(model-20261211:row identity); independent of queries and "
            "retrieval outcomes"
        ),
        "population_warning": "Non-proportional source/kind subset; no full-library inference",
        "index_digest": corpus.index.manifest["digest"],
        "index_rows": len(corpus.names),
        "rows": selected,
        "selected_rows": len(selected),
        "strata": coverage,
        "threads": 2,
        "batch_size": 1,
        "max_tokens": 512,
        "text_sha256": "sha256:"
        + hashlib.sha256(json.dumps(texts, ensure_ascii=False).encode()).hexdigest(),
        "small_model": MODELS[LOOKUP_MODEL].fingerprint(),
        "large_model": model.fingerprint(),
        "small_vectors_sha256": corpus.index.manifest["files"]["vectors.npy"],
        "query_vector_data_sha256": "sha256:"
        + hashlib.sha256(corpus.query_vectors.tobytes()).hexdigest(),
        "pooling": "CLS, L2 normalisation for both; same tokenizer SHA and documented query prefix",
        "candidate_depths": [50, 100, 200],
        "query_selection": (
            "All original tuning and external queries counted for corpus "
            "coverage; identical corpus-covered query cohort encoded/evaluated "
            "for both models"
        ),
        "quantisation_trigger": (
            "Covered-query MRR@10 gain >= 0.03 with paired 95% interval entirely positive"
        ),
    }
    if CONFIG.exists():
        if json.loads(CONFIG.read_text(encoding="utf-8")) != config:
            raise RuntimeError("Model configuration changed")
    else:
        write(CONFIG, config)
    work.mkdir(parents=True, exist_ok=True)
    return config, model, selected, texts


def encode(corpus, models, work):
    config, model, rows, texts = prepare(corpus, models, work)
    path = work / "large-documents.npy"
    checkpoint = work / "large-progress.json"
    progress = (
        json.loads(checkpoint.read_text())
        if checkpoint.exists()
        else {"completed": 0, "seconds": 0}
    )
    matrix = np.lib.format.open_memmap(
        path, mode="r+" if path.exists() else "w+", dtype=np.float32, shape=(len(rows), 1024)
    )
    encoder = embed.load(model, models, max_tokens=512, batch_size=1, threads=2)
    start = time.perf_counter()
    initial = progress["completed"]
    for offset in range(initial, len(rows), 32):
        end = min(offset + 32, len(rows))
        encoder.embed(texts[offset:end], out=matrix[offset:end])
        matrix.flush()
        current = {
            "completed": end,
            "seconds": progress["seconds"] + time.perf_counter() - start,
            "memory": memory_mb(),
        }
        write(checkpoint, current)
        if offset == initial or end % 256 < 32 or end == len(rows):
            show(current)
        if current["memory"]["working_mb"] is not None and current["memory"]["working_mb"] > 10000:
            raise RuntimeError("Stop: process working set exceeds 10 GB")
        if current["seconds"] > 3 * 3600:
            raise RuntimeError("Stop: initial model-control CPU budget exceeded three hours")
    write(
        RESULT / "embedding.json",
        dict(
            config=config,
            **current,
            vectors_sha256=digest(path),
            bytes=path.stat().st_size,
            note="Measured indexing time for the selected subset only",
        ),
    )


def evaluate(corpus, assets, models, work):
    config, model, rows, texts = prepare(corpus, models, work)
    tokenizer = Tokenizer.from_file(str(models / "bge-large-en-v1.5/tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    document_lengths = [len(tokenizer.encode(text).ids) for text in texts]
    progress = json.loads((work / "large-progress.json").read_text())
    if progress["completed"] != len(rows):
        raise RuntimeError("Stronger document embeddings incomplete")
    selected = np.array(rows, dtype=np.int64)
    lib_rows = {lib: selected[corpus.libraries[selected] == lib] for lib in corpus.lib_rows}
    available = {lib: {corpus.names[r] for r in rs} for lib, rs in lib_rows.items()}
    queries = corpus.tuning + corpus.external
    covered = [i for i, q in enumerate(queries) if set(q["answers"]) & available[q["library"]]]
    large = embed.load(model, models, max_tokens=512, batch_size=1, threads=2)
    start = time.perf_counter()
    large_times = []
    large_values = []
    for i in covered:
        query_start = time.perf_counter()
        large_values.append(large.embed([queries[i]["query"]], query=True)[0])
        large_times.append(time.perf_counter() - query_start)
    qlarge = np.asarray(large_values, dtype=np.float32)
    query_seconds = time.perf_counter() - start
    large_memory = memory_mb()
    # Release the large model before opening the baseline encoder; this remains CPU-only.
    del large
    import gc

    gc.collect()
    small = embed.load(
        MODELS[LOOKUP_MODEL], assets / "cache/models", max_tokens=512, batch_size=1, threads=2
    )
    small_document_start = time.perf_counter()
    small_document_vectors = small.embed(texts)
    small_document_seconds = time.perf_counter() - small_document_start
    reused_documents = np.asarray(corpus.index.vectors[selected])
    document_agreement = float(np.max(np.abs(small_document_vectors - reused_documents)))
    if document_agreement > 1e-4:
        raise RuntimeError("Fresh small embeddings differ from the reused control vectors")
    external_needed = [i for i in covered if i >= len(corpus.tuning)]
    small_times = []
    small_values = {}
    for i in covered:
        query_start = time.perf_counter()
        small_values[i] = small.embed([queries[i]["query"]], query=True)[0]
        small_times.append(time.perf_counter() - query_start)
    qexternal = [small_values[i] for i in external_needed]
    qsmall = {i: corpus.query_vectors[i] for i in covered if i < len(corpus.tuning)}
    qsmall.update(dict(zip(external_needed, qexternal, strict=True)))
    query_agreement = max(float(np.max(np.abs(qsmall[i] - small_values[i]))) for i in covered)
    if query_agreement > 1e-4:
        raise RuntimeError("Fresh small query embeddings differ from cached tuning vectors")
    qlarge = dict(zip(covered, qlarge, strict=True))
    positions = {r: i for i, r in enumerate(rows)}
    large_vectors = np.load(work / "large-documents.npy", mmap_mode="r")
    matrices = {
        lib: (
            rs,
            np.asarray(corpus.index.vectors[rs]),
            np.asarray(large_vectors[[positions[int(r)] for r in rs]]),
        )
        for lib, rs in lib_rows.items()
    }
    records = []
    latency = {"A": [], "B": []}
    for i, q in enumerate(queries):
        answerable = i in qsmall
        record = {**q, "answerable": answerable, "methods": {}}
        for method in "AB":
            if not answerable:
                record["methods"][method] = outcome(corpus, q, [], [])
                continue
            rs, sm, lg = matrices[q["library"]]
            matrix = sm if method == "A" else lg
            vector = qsmall[i] if method == "A" else qlarge[i]
            start = time.perf_counter()
            scores = matrix @ vector
            raw = top(rs, scores)
            mapping = np.empty(len(corpus.names), dtype=np.float32)
            mapping[rs] = scores
            ranking = ordered(corpus, raw, mapping)
            latency[method].append(time.perf_counter() - start)
            record["methods"][method] = outcome(corpus, q, raw, ranking)
        records.append(record)
    covered_records = [r for r in records if r["answerable"]]
    report = summarise(covered_records, ["A", "B"])
    main = report.get("tuning:all", {})
    effect = main.get("paired", {}).get("B", {}).get("rr10")
    trigger = bool(effect and effect["change"] >= 0.03 and effect["ci95"][0] > 0)
    result = {
        "config": config,
        "queries": records,
        "covered_summary": report,
        "coverage_adjusted_summary": summarise(records, ["A", "B"]),
        "covered_queries": len(covered),
        "all_queries": len(queries),
        "large_query_embedding_seconds": query_seconds,
        "small_document_embedding_seconds": small_document_seconds,
        "small_document_control_max_abs_difference": document_agreement,
        "small_query_control_max_abs_difference": query_agreement,
        "query_embedding_latency_seconds": {
            name: {
                "observations": len(values),
                "warmup_excluded": min(5, len(values)),
                "median": float(np.median(values[5:])),
                "p95": float(np.quantile(values[5:], 0.95)),
            }
            for name, values in [("small", small_times), ("large", large_times)]
        },
        "document_token_profile": {
            "rows": len(texts),
            "over_512_tokens": sum(n > 512 for n in document_lengths),
            "max_untruncated_tokens": max(document_lengths),
        },
        "query_token_profile": {
            "covered_queries": len(covered),
            "over_512_tokens": sum(
                len(tokenizer.encode(model.query_prefix + queries[i]["query"]).ids) > 512
                for i in covered
            ),
        },
        "large_process_memory": large_memory,
        "query_embedding_samples_seconds": {"small": small_times, "large": large_times},
        "search_samples_seconds": latency,
        "search_latency_seconds": {
            k: {"median": float(np.median(v)), "p95": float(np.quantile(v, 0.95))}
            for k, v in latency.items()
        },
        "quantisation_triggered": trigger,
        "external_missing_queries": sum(
            not r["answerable"] for r in records if r["split"] == "external"
        ),
        "limitation": (
            "Subset is source/kind stratified, not proportional; do not "
            "extrapolate to full-corpus retrieval"
        ),
    }
    write(RESULT / "evaluation.json", result)
    show(main)
    show({"quantisation_triggered": trigger})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--stage", choices=["prepare", "embed", "evaluate"], required=True)
    args = parser.parse_args()
    corpus = Corpus(args.assets)
    if args.stage == "prepare":
        config, _, _, _ = prepare(corpus, args.models, args.work)
        show({"selected_rows": config["selected_rows"], "strata": config["strata"]})
    elif args.stage == "embed":
        encode(corpus, args.models, args.work)
    else:
        evaluate(corpus, args.assets, args.models, args.work)


if __name__ == "__main__":
    main()
