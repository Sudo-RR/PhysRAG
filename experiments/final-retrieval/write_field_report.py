"""Render only a completed field experiment, without recomputing retrieval."""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def table(metrics):
    lines = [
        "| Method | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for name, m in metrics.items():
        if m is None:
            continue
        recalls = " / ".join(f"{100 * m[f'recall@{k}']:.1f}%" for k in (50, 100, 200))
        lines.append(
            f"| {name} | {m['queries']} | {m['mrr@10']:.4f} | {100 * m['hit@1']:.1f}% | "
            f"{100 * m['hit@5']:.1f}% | {100 * m['hit@10']:.1f}% | {recalls} |"
        )
    return lines


def main():
    data = read(HERE / "results/fields/evaluation.json")
    embedding = read(HERE / "results/fields/embedding.json")
    records = data["queries"]
    lines = [
        "# Independent docstring retrieval — 11 December 2026",
        "",
        "This completed experiment adds an independent docstring embedding channel to the "
        "existing combined BGE-small representation. All candidate searches cover the complete "
        "eligible V2 corpus. It does not alter production retrieval or use "
        "agent labels for tuning.",
        "",
        "## Corpus and controlled methods",
        "",
        "[Sealed configuration](../experiments/final-retrieval/field-config.json) pins the "
        "358,711-row V2 index, model and query-vector digests. Independently embed the stripped "
        "docstring alone for every nonempty eligible docstring: 111,723 rows (31.1% of the index). "
        "Rows without docstrings have no vector in that channel; they remain available in the "
        "combined channel. No declaration name, signature or contextual text "
        "is added to docstrings. "
        "BGE-small-en-v1.5 uses its checked official ONNX/tokenizer, 384 dimensions, CLS and L2 "
        "normalization, documented query prefix, 512 tokens, batch one and two CPU threads.",
        "",
        "| Method | Candidate selection and final order |",
        "| --- | --- |",
        "| A | Existing combined vectors; cosine then existing namespace ordering |",
        "| B | Independent docstring vectors; cosine then the same namespace ordering |",
        "| C | Alternate A/B candidates, deduplicate under one shared total "
        "budget; combined-score namespace ordering |",
        "| D | Full-corpus raw maximum cosine across the two channels; namespace ordering |",
        "| E | C's 200 candidates, all cross-encoded with the pinned FP32 GTE "
        "model, on 24 predeclared tuning queries |",
        "",
        "Candidate recall@50/100/200 measures membership before final ordering, under the same "
        "total budget for every method. MRR and Hit@k use the final order of the 200-candidate "
        "pool. E is a 200-candidate reranking control, not a separately rerun 50/100-candidate "
        "quality experiment. An uncapped union of A's 200 and B's 200 is a separate ceiling "
        "with up to 400 candidates; it is never called fixed-budget recall@200. No weights or "
        "parameters were fitted to the observed misses.",
        "",
        "The first gate reproduced the frozen V2 baseline: tuning MRR@10 0.4794 and 799/932 "
        "targets in the 200 candidates. The six tuning files total 932 queries. MathlibQR is "
        "external ([LeanSearch-v2, Apache-2.0](https://github.com/frenzymath/LeanSearch-v2)), "
        "pinned at `94f4888cbaf9`, with all nonempty query styles and explicit "
        "absent-target accounting. "
        "Neither is newly independent held-out validation. Intervals use 2,000 paired bootstrap "
        "resamples, seed 20261211; MathlibQR variants are clustered by target.",
    ]
    for split, label in [("tuning", "Tuning"), ("external", "MathlibQR external")]:
        group = [r for r in records if r["split"] == split]
        covered = [r for r in group if r["answerable"]]
        absent = sorted({r["unit"] for r in group if not r["answerable"]})
        doccovered = sum(r["doc_answerable"] for r in group)
        lines += [
            "",
            f"## {label}",
            "",
            f"{len(group)} queries, {len(covered)} with an accepted target in the corpus; "
            f"{len(absent)} missing target units. {doccovered} queries have an accepted "
            "target with a nonempty docstring. All-query metrics retain missing targets as misses.",
            "",
        ]
        lines += table(
            {k: v for k, v in data["summary"][split + ":all"]["metrics"].items() if k in "ABCD"}
        )
        lines += ["", "Corpus-covered queries only:", ""]
        lines += table(
            {
                k: v
                for k, v in data["covered_summary"][split + ":all"]["metrics"].items()
                if k in "ABCD"
            }
        )
        lines += [
            "",
            "Changes against A (all queries):",
            "",
            "| Method | MRR change (95% interval) | Recall@200 change (95% "
            "interval) | Recovered A candidate misses |",
            "| --- | --- | --- | ---: |",
        ]
        for method in "BCD":
            result = data["summary"][split + ":all"]
            effects = result["paired"][method]
            values = []
            for metric in ("rr10", "recall@200"):
                e = effects[metric]
                values.append(f"{e['change']:+.4f} ({e['ci95'][0]:+.4f} to {e['ci95'][1]:+.4f})")
            lines.append(
                f"| {method} | {values[0]} | {values[1]} | {len(result['recovered'][method])} |"
            )
        ceiling = sum(r["uncapped_union_recall_at_200_per_channel"] for r in group)
        lines += [
            "",
            f"Uncapped up-to-400-candidate union ceiling: {ceiling}/{len(group)} "
            f"({ceiling / len(group):.1%}); this spends a larger budget.",
        ]
        if absent:
            lines += ["", "Missing target units: " + ", ".join(f"`{x}`" for x in absent) + "."]
    lines += [
        "",
        "## Query categories and reranking",
        "",
        "| Query file/style | Queries | A MRR | B MRR | C MRR | D MRR | A "
        "recall@200 | C recall@200 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, summary in data["summary"].items():
        if name.endswith(":all"):
            continue
        m = summary["metrics"]
        lines.append(
            f"| {name} | {m['A']['queries']} | "
            + " | ".join(f"{m[a]['mrr@10']:.4f}" for a in "ABCD")
            + f" | {m['A']['recall@200']:.1%} | {m['C']['recall@200']:.1%} |"
        )
    lines += [
        "",
        "The predeclared 24-query reranking subset (compare every method on these same queries):",
        "",
    ]
    lines += table(data["rerank_subset_summary"]["tuning:all"]["metrics"])
    e = data["rerank_subset_summary"]["tuning:all"]["paired"]["E"]["rr10"]
    lines += [
        "",
        f"E versus A MRR change {e['change']:+.4f}, paired 95% interval "
        f"{e['ci95'][0]:+.4f} to {e['ci95'][1]:+.4f}. This small subset cannot establish "
        "a full-query or agent benefit. Recovered query IDs and every per-query rank, "
        "candidate membership and miss are retained in the raw results.",
        "",
        "## Local resource cost",
        "",
        f"Docstring indexing took {embedding['seconds']:.1f} seconds for "
        f"{embedding['completed']:,} documents. Additional vector/row files occupy "
        f"{embedding['additional_storage_bytes']:,} bytes. "
        f"{embedding['at_token_limit']} documents reached the 512-token limit; this is "
        "an upper bound on truncated documents, since exact-length inputs also count. "
        "The independent vectors are FP32; no weights or generated indexes are in Git.",
        "",
        f"Evaluation took {data['evaluation_seconds']:.1f} seconds, including the "
        "24 rerankings and external query embedding. Process lifetime peak working set "
        f"was {data['process_memory']['peak_mb']:.1f} MiB; it includes the index, model "
        "and array copies. The committed process snapshot records embedding memory "
        "observed during the run, not an isolated model-only allocation.",
        "",
        "| Candidate selection | Median seconds | P95 seconds |",
        "| --- | ---: | ---: |",
    ]
    for m, v in data["latency_seconds"].items():
        lines.append(f"| {m} | {v['median']:.6f} | {v['p95']:.6f} |")
    times = data["rerank_seconds"]
    lines += [
        "",
        f"The {len(times)} cross-encoder calls took {sum(times):.1f} seconds in total. "
        "Candidate timings exclude query embedding and final namespace ordering; ten "
        "warmups are omitted. C/D timings include both channel searches; D conservatively "
        "also includes their separate top-k overhead. CPU experiments overlapped, so "
        "these are descriptive loaded-machine measurements, not clean speed ratios.",
        "",
        "## Interpretation",
        "",
        "Assess candidate recovery separately from final ranking: a recovered declaration "
        "does not automatically improve MRR, and an uncapped union does not demonstrate "
        "fixed-budget improvement. The paired results above support only this specific "
        "docstring channel and these previously used tuning/external queries. They do "
        "not establish savings for a reasoning agent or Frontier. No production channel, "
        "encoder, reranker or server default was changed.",
        "",
        "[Raw results](../experiments/final-retrieval/results/fields/evaluation.json), "
        "[incremental query log](../experiments/final-retrieval/results/fields/queries.jsonl), "
        "[embedding ledger](../experiments/final-retrieval/results/fields/embedding.json), "
        "[runner](../experiments/final-retrieval/field_recall.py) and "
        "[reproduction commands](../experiments/final-retrieval/README.md).",
    ]
    (ROOT / "docs/field-retrieval-evaluation.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
