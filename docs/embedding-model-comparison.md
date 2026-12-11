# CPU embedding-model comparison — 11 December 2026

The tested BGE-large control does not improve tuning MRR on the selected corpus and costs substantially more CPU time than BGE-small. This is a deliberately limited source/kind subset, with no accepted formal-theorem targets: it cannot determine the best encoder for the full library, exhaust open-model alternatives, or establish that encoder size is the principal bottleneck. Production defaults remain unchanged.

## Selection and controls

A local, outcome-blind 16-row feasibility probe preceded the [sealed model configuration](../experiments/final-retrieval/model-config.json) and retrieval outcomes. BGE-large was selected as a practical stronger official self-contained ONNX control with matching BGE tokenizer, query-prefix and CLS semantics. The [survey](../experiments/final-retrieval/results/model-survey.json) records pinned alternatives:

| Candidate | License / format | Decision |
| --- | --- | --- |
| [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) | Apache-2.0; instruction-aware queries, last-token pooling | Not tested. Community ONNX conversion requires external weights and separate conversion/license/format verification; outside this bounded control |
| [BGE-base-en-v1.5](https://huggingface.co/BAAI/bge-base-en-v1.5) | MIT; official ONNX | Practical fallback, not tested after the larger control passed feasibility |
| [BGE-large-en-v1.5](https://huggingface.co/BAAI/bge-large-en-v1.5) | MIT; official FP32 ONNX | Tested with the existing verified CPU loader |
| [Jina v2 base code](https://huggingface.co/jinaai/jina-embeddings-v2-base-code) | Apache-2.0; code-oriented ONNX | Investigated but not tested; selected the BGE-family control to isolate capacity with the same tokenizer and input conventions |

Untested alternatives have no measured ranking or speed result here. No remote inference, GPU, paid API, API key or new production dependency was used. Weights remain outside Git.

The tested identifier is `BAAI/bge-large-en-v1.5`, revision `d4aa6901d3a41ba39fb536a557fa166f842b0e09`; the official 1,336,854,281-byte ONNX has SHA-256 `69ed3f810d3b6d13f70dff9ca89966f39c0a0e877fb88211be7bcc070df2a2ce`. Its [manifest](../experiments/final-retrieval/results/strong-model-manifest.json) pins tokenizer and ancillary files. The small control is `BAAI/bge-small-en-v1.5`, revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`; its file fingerprints are also in the configuration. Both use CLS pooling, L2 normalization, the same verified WordPiece tokenizer and documented prefix, a 512-token limit and batch one. Dimensions are 384 versus 1,024.

Select up to 256 rows per source/kind stratum by SHA-256 of a fixed seed and row identity, independently of query labels and retrieval outcomes. This yields 2,346 of 358,711 V2 rows (0.65%): source/kind-balanced, not proportional or representative of full-library difficulty. Both encoders see exactly those identities and exact combined text strings. Both use exact NumPy cosine search, the same library restrictions, 200 candidates and existing namespace ordering. Candidate recall@50/100/200 is measured before ordering. No cross-encoder or graph ranking is involved.

Small document and tuning-query vectors are reused from the checked frozen artifacts. Fresh CPU recomputation on all selected documents and covered queries verified the control: maximum absolute document difference 2.38e-07; query difference 0. This guards against an input/prefix/vector mismatch masquerading as a model effect.

## Coverage and quality

Only 94/932 tuning queries have an accepted target in this subset: 75 physics API-map queries, 13 overview concepts, five undergraduate concepts and one known-answer query. Mathlib-100 and Mathlib-1000 have **zero** target coverage. MathlibQR contributes 69/946 nonempty query variants for 14/200 target declarations; 877 variants have absent targets. Exact names are never substituted. The raw results retain every query, including absent-target misses. Covered-query metrics below use identical cohorts for both encoders.

| Cohort | Encoder | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| Tuning covered | BGE-small | 94 | 0.7528 | 69.1% | 83.0% | 90.4% | 96.8% / 98.9% / 100.0% |
| Tuning covered | BGE-large | 94 | 0.7009 | 57.4% | 86.2% | 91.5% | 97.9% / 98.9% / 98.9% |
| MathlibQR covered | BGE-small | 69 | 0.6016 | 56.5% | 63.8% | 66.7% | 76.8% / 81.2% / 88.4% |
| MathlibQR covered | BGE-large | 69 | 0.5588 | 49.3% | 66.7% | 71.0% | 85.5% / 88.4% / 88.4% |


| Cohort | Large − small MRR (95% interval) | Improved / worsened queries | Recall@200 change (95% interval) |
| --- | --- | ---: | --- |
| Tuning covered | -0.0519 (-0.1033 to -0.0018) | 13 / 20 | -0.0106 (-0.0319 to +0.0000) |
| MathlibQR covered | -0.0428 (-0.1265 to +0.0516) | 7 / 11 | +0.0000 (-0.0429 to +0.0448) |

Intervals use 2,000 paired resamples, seed 20261211; tuning resamples queries and MathlibQR resamples target declarations, preserving correlated styles. The external interval spans zero and has only 14 independent target clusters. Exploratory subgroup intervals, especially one-query categories, do not establish generalization.

| Covered query file | Queries | Small MRR | Large MRR |
| --- | ---: | ---: | ---: |
| external:q1a_lean | 14 | 0.6190 | 0.4952 |
| external:q1b_latex | 14 | 0.4429 | 0.4405 |
| external:q1c_natural | 14 | 0.6429 | 0.4614 |
| external:q2_slogan | 13 | 0.5879 | 0.6795 |
| external:q3_nickname | 13 | 0.7692 | 0.7692 |
| external:q4_special_case | 1 | 0.0000 | 0.1667 |
| tuning:known-answers | 1 | 1.0000 | 0.3333 |
| tuning:mathlib-overview | 13 | 0.8013 | 0.7756 |
| tuning:mathlib-undergrad | 5 | 0.6333 | 0.6917 |
| tuning:physlib-api-maps | 75 | 0.7490 | 0.6934 |

The raw `coverage_adjusted_summary` includes absent targets as misses. Those low coverage-adjusted scores describe this deliberately restricted corpus; they are not full-V2 retrieval scores. The tuning aggregate is dominated by physics, so it cannot settle theorem retrieval or a general encoder-quality hypothesis.

## Local compute cost

Measurements use Windows on an Intel Core Ultra 7 155U (12 cores / 14 logical processors, about 31.5 GiB physical RAM), `CPUExecutionProvider`, two ONNX intra-op threads and BLAS limit two. Exact package versions and loaded-machine conditions are in [hardware.json](../experiments/final-retrieval/results/hardware.json). Other CPU experiments overlapped. These are descriptive timings, not controlled hardware speed claims.

| Measurement | Small | Large |
| --- | ---: | ---: |
| Selected-document encoding, 2,346 rows | 176.8 s | 2083.8 s |
| Raw FP32 document vectors | 3,603,456 bytes | 9,609,216 bytes |
| Warm query embedding median | 26.3 ms | 275.1 ms |
| Warm query embedding p95 | 60.2 ms | 636.3 ms |
| Subset search + namespace median | 1.24 ms | 1.35 ms |
| Subset search + namespace p95 | 2.10 ms | 2.09 ms |

Large document indexing peaked at 4115.1 MiB process working set; query evaluation peaked at 4123.0 MiB. These process figures include index/runtime allocations, not just weights. The small timing is a fresh control recomputation; its indexing-stage peak was not separately measured, so no invented small-model memory ratio is reported. Vector-file size includes a 128-byte header beyond the raw arrays. Warm query metrics use the same 163 queries and exclude five initial observations; raw samples are retained.

Two of the 2,346 selected texts exceed 512 tokens (maximum 885); both models truncate those same texts. None of the 163 covered query inputs exceeds 512 tokens. Query formatting and truncation are therefore controlled rather than silently differing between models.

## Decision and limitations

The predeclared quantization trigger requires covered-tuning MRR gain of at least 0.03 with a paired 95% interval entirely above zero. It was **not met**; CPU quantization was not run. There is no quantization-preservation result to report.

Keep BGE-small as the current control. This larger same-family model is slower and does not improve the measured tuning MRR; it does not justify changing defaults or adding serving infrastructure. It also does not prove that larger, newer or code-specific encoders cannot help. A stronger future conclusion needs outcome-blind corpus coverage that includes formal theorem targets, broader independent validation and a practical full-corpus indexing plan. Do not infer full-library quality, Frontier costs, agent token savings or GPU performance from this subset.

[Raw evaluation](../experiments/final-retrieval/results/model/evaluation.json), [indexing ledger](../experiments/final-retrieval/results/model/embedding.json), [probe](../experiments/final-retrieval/results/model-probe.json), [runner](../experiments/final-retrieval/embedding_comparison.py), and [commands](../experiments/final-retrieval/README.md).
