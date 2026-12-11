# Final retrieval diagnostics (experimental)

This directory preserves the proposed sampling/configuration and actual execution
of the 11 December 2026 follow-up. It does not change frozen benchmark gates or
production model/ranking defaults. Read [PROTOCOL.md](PROTOCOL.md) before interpreting
results. All field/model quality evaluation uses tuning queries and the separately
labelled MathlibQR external set, never the continuity agent labels for tuning.

## Inputs and environment

Run from the repository root with the locked Python 3.12 environment:

```powershell
uv sync --locked --extra dense
$assets = 'C:/Users/rithw/source/repos/PhysRAG/runs'
$models = 'runs/final-evaluation/models'
$fields = 'runs/final-evaluation/fields'
$stronger = 'runs/final-evaluation/stronger'
```

`$assets` holds the existing checked `v2-index`, `graph-prod`, pinned Git snapshot
repositories, `cache/models`, tuning query vectors and
`mathlibqr-94f4888cbaf9/MathlibQR.json`. Configurations record content hashes; local
paths are conveniences, not identities. See the repository GAPS artifact table for
rebuild instructions. MathlibQR is from [frenzymath/LeanSearch-v2](https://github.com/frenzymath/LeanSearch-v2/blob/94f4888cbaf9/benchmark/MathlibQR.json), Apache-2.0, SHA-256 `0ce093ebb9da90c046d10b4e50a901edd8237a5aef357df1a3e08f5f5c1a1294`; its 946 query variants describe 200 targets. No index, graph, model weights or credentials are committed.
The scripts use existing `physrag.dense.embed` verified CPU ONNX inference, two
threads, FP32 vectors and exact NumPy cosine search. No remote inference is called.
Weights are free downloads with pinned revisions, license checks and SHA-256 checks.

## Subscription agent

If the pinned reranker is not already cached, fetch its free files before the backend gate:

```powershell
.venv/Scripts/physrag.exe dense fetch --model gte-reranker-modernbert-base --cache-dir "$assets/cache"
```

```powershell
.venv/Scripts/python.exe experiments/final-retrieval/agent_evaluation.py --assets $assets --phase prepare
.venv/Scripts/python.exe experiments/final-retrieval/agent_evaluation.py --assets $assets --phase smoke
.venv/Scripts/python.exe experiments/final-retrieval/agent_evaluation.py --assets $assets --phase initial
.venv/Scripts/python.exe experiments/final-retrieval/agent_evaluation.py --assets $assets --phase expand
.venv/Scripts/python.exe experiments/final-retrieval/agent_analysis.py --assets $assets
```

These commands are provenance/reproduction instructions, not authorization to remove
or overwrite the committed observations. The controller skips existing attempts;
repeat inference requires a new experiment identity/output directory. Expansion in
this experiment stopped at its predeclared 30% allowance reserve. The local Codex
CLI must authenticate through ChatGPT, expose the exact fixed model and experimental
dynamic tools, and show ordinary allowance with no funded/unlimited overflow credits.
Any API-key-only setup, payment requirement, isolation failure or model substitution
stops the experiment. It uses existing subscription allowance, not API credits.
Claude's read-only compatibility probe remains unauthenticated; no Claude inference
or token comparison is claimed.

`results/agent` contains 70 actual attempts: 17 complete four-arm blocks and two
unmatched failures. `results/setup-invalid-reranker` preserves all 12 invalid setup
attempts and the diagnosed reason. `audited-analysis.json` derives the matched
comparison and complete expenditure ledger from raw JSONL. `summary.json` retains
all observed per-arm totals, whose sample sizes differ; do not treat those unequal
arm totals as a paired comparison. The initial-10 snapshot is preserved.

## Independent docstring channel

```powershell
.venv/Scripts/python.exe experiments/final-retrieval/field_recall.py --assets $assets --work $fields --stage baseline
.venv/Scripts/python.exe experiments/final-retrieval/field_recall.py --assets $assets --work $fields --stage embed
.venv/Scripts/python.exe experiments/final-retrieval/field_recall.py --assets $assets --work $fields --stage evaluate
```

The baseline gate reproduces tuning MRR@10 0.4794 and candidate recall 799/932 at
200. Documents are independently embedded from stripped docstrings only; missing
docstrings have no vector. All 358,711 eligible V2 rows remain searchable in the
combined and maximum-score channels; the independent channel has 111,723 rows.
The union spends one total candidate budget (50/100/200), alternates channels and
deduplicates. Its final order uses combined cosine and the existing namespace rule.
The uncapped two-channel union is an explicitly larger candidate ceiling, never
reported as recall at the same budget. E cross-encodes all 200 union candidates on
24 predeclared hash-selected tuning queries; compare E only on that same subset.

## Stronger CPU encoder control

```powershell
.venv/Scripts/python.exe experiments/final-retrieval/fetch_stronger.py "$models/bge-large-en-v1.5"
.venv/Scripts/python.exe experiments/final-retrieval/encoder_probe.py --assets $assets --models $models
.venv/Scripts/python.exe experiments/final-retrieval/embedding_comparison.py --assets $assets --models $models --work $stronger --stage prepare
.venv/Scripts/python.exe experiments/final-retrieval/embedding_comparison.py --assets $assets --models $models --work $stronger --stage embed
.venv/Scripts/python.exe experiments/final-retrieval/embedding_comparison.py --assets $assets --models $models --work $stronger --stage evaluate
```

The download helper writes only to the explicitly supplied model directory. The fixed source/kind
hash sample contains 2,346 rows, independent of query answers and retrieval outcomes.
BGE-small and BGE-large search exactly the same rows and combined text, with the same
WordPiece tokenizer, 512-token limit, documented query prefix, CLS pooling, candidate
depth and namespace order. Small vectors are reused from the checked V2 artifact.
Absent targets are reported separately; quality on the covered subset does not mean
full-library quality. Quantization is conditional on the sealed substantial-gain
trigger, not a default requirement or production recommendation.

CPU indexing and query timings are measurements on this machine. Jobs overlapped;
latency is descriptive under that load. Storage is explicit FP32 array/file size.
MathlibQR intervals resample targets jointly across their query styles; tuning
intervals resample queries. Both use 2,000 draws with seed 20261211. Raw per-query
outcomes and configuration permit recalculation without inference.
