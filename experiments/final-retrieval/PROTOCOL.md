# Final retrieval protocol (sealed before agent inference)

Base: main at 383129959837db605d6725a9c94c6d18b073cb7b; reuse V2 evidence
index d0ccf27e..., frozen graph 6135e584..., and existing pinned local models.
Production defaults and previous results are unchanged.

## Agent hypothesis and stopping rule

C isolates complete evidence packets from B ordinary lookup; D isolates the pinned
cross-encoder from C. All retain identical bounded grep/read tools. Configuration
agent-config.json seals 30 new tasks, disjoint from the prior 10-task pilot, before
inference. These retrieval queries have been inspected in past work: continuity,
not independent validation. At each task index, rotate ABCD/BCDA/CDAB/DABC.

Smoke: one task per arm; then initial 10 tasks per arm. Expand to the remaining 20
only while ordinary subscription allowance is available, preserving a 30% reserve
in both windows. No API keys, API services or overflow credits. Preserve every
attempt and all missing telemetry. Main outcome: total reported tokens per accepted
discovery, failed attempts included, with paired task bootstrap intervals (2000,
seed 20261211). Also report success-rate change intervals, uncached/cached input,
output/reasoning subsets without double counting, tool text bytes/calls, source
reads, task time, tool execution and reranking time. No Frontier savings claim.

Source signatures and JSON packets are never truncated by the transport fence;
responses that exceed the remaining budget become explicit bounded errors.

## Independent-channel hypothesis

Docstrings independently embedded with the existing BGE-small can recover targets
outside the combined representation's candidates. First count field coverage and
profile CPU embedding. Search the complete selected corpus, using exact NumPy.
Prefer the complete eligible V2 corpus if the measured CPU cost is practical;
otherwise use a deterministic module-hash subset chosen without retrieval outcomes.
Report corpus/target coverage separately. Compare combined, docstring only, balanced
candidate union, raw maximum-score pooling, and union plus the pinned cross-encoder
on a predeclared hash subset if reranking all queries is too costly. No mean pooling
or generic RRF. Report recall@50/100/200 at fixed candidate budgets, MRR@10,
Hit@1/5/10, recovered candidate misses, per query file, and paired uncertainty.
Use tuning queries; MathlibQR is external, reporting absent targets.
Stop field expansion if this channel shows no useful positive evidence.

## Stronger encoder control

Inspect Qwen3-Embedding-0.6B, BGE-base/large and an open code encoder for license,
CPU ONNX support, memory and indexing cost. Select the strongest practical local
control after a bounded throughput probe, before reading its retrieval outcomes.
Use exactly the same selected identities, text strings, query sets, candidate
depth and NumPy search for small/strong encoders. Only documented model-specific
prefix/pooling/tokenizer requirements differ. Report truncation, resource cost and
coverage; no full-library claim for a subset. Quantisation is conditional on a
substantial positive model effect. No production adoption by default.
