# ADR 0004: Retrieval models and the declaration graph

- **Status:** Proposed
- **Date:** 2026-12-05
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §5.2, §6.2, §6.3, §10.1, §10.2, §14

## Context

[ADR 0003](0003-serving-engines.md) decides how vectors are stored and searched. It does not decide which models make the vectors. [ADR 0001](0001-primary-stack.md) leaves "the embedding model and its licence" open. This record proposes how PhysRAG chooses its retrieval models, and where its declaration graph comes from.

### What the specification asks

- **Embeddings (§5.2).**
  - Embed a deterministic combination of name, signature, docstring, module and API vocabulary.
  - Support local open-weight models, and evaluate a CPU-capable baseline against stronger Lean-aware or code-aware alternatives.
  - Pin model and tokenizer revisions, dimensions, normalisation, pooling and representation version. Never mix incompatible embedding spaces.
- **Retrieval paths (§6.2).** Exact lookup, lexical, dense semantic, structural, and a typed dependency graph (`USES_IN_TYPE`, `USES_IN_BODY` and others). Ranks are fused, and graph expansion and reranking can be switched off for ablation.
- **Query modes (§6.3).**
  - `research`: an English question.
  - `proof`: a Lean goal with its hypotheses.
  - `duplicate_check`: a proposed signature.
  - `exact`: a name.
- **Gates (§10.3).**
  - Q05: natural-language retrieval, Hit@10 ≥ 85% and MRR@10 ≥ 0.65.
  - Q06: multi-premise retrieval, macro Recall@20 ≥ 75%.
  - Q08: ranking quality.
- **Baselines (§10.2).** B (lexical only), C (dense only), E (hybrid) and F (hybrid with graph context), compared on the same corpus.

The two main query types differ in kind. `research` queries are English. `proof` queries are Lean goals. A model trained for one is not evidence for the other.

### Models available

Facts as of 5 December 2026, from the sources linked.

**General text models.** These are trained on English and code, not on Lean:

| Model | Licence | Parameters | Dimensions | ONNX file |
| --- | --- | ---: | ---: | ---: |
| [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) | MIT | 33M | 384 | 133 MB |
| [jinaai/jina-embeddings-v2-base-code](https://huggingface.co/jinaai/jina-embeddings-v2-base-code) | Apache-2.0 | 161M | 768 | 642 MB (162 MB int8) |

**Lean-trained retrievers.** These map a Lean goal to the premises that prove it:

- **LeanDojo's ReProver retriever** ([model](https://huggingface.co/kaiyuy/leandojo-lean4-retriever-byt5-small), [code](https://github.com/lean-dojo/ReProver), [paper](https://arxiv.org/abs/2306.15626)):
  - **Model:** the ByT5-small encoder, 218M parameters by its weight file, with 1,472 dimensions. MIT licence, safetensors weights.
  - **Inputs:** queries are proof states only; premises are encoded as their Lean source.
  - **Age:** trained on LeanDojo Benchmark 4, a 2024 Mathlib. The weights were last updated on 16 July 2024.
  - **Score:** re-run on that benchmark's random split, it reaches Recall@10 39.60% and MRR 0.328 ([Petrovčič et al., 2025](https://arxiv.org/html/2510.23637v2), Table 1).
- **LeanHammer's premise selector** ([paper](https://arxiv.org/html/2506.07477v1), [model](https://huggingface.co/l3lab/all-distilroberta-v1-lr2e-4-bs256-nneg3-ml-ne2), [training code](https://github.com/hanwenzhu/LeanHammer-training)):
  - **Model:** an encoder fine-tuned from all-distilroberta-v1. The paper's large model has 82M parameters and 768 dimensions.
  - **Inputs:** queries are proof states. Premises are signatures printed with notation off and fully qualified names.
  - **Kept current:** the model repository has one revision per Lean release, from v4.21.0 to v4.36.0. The v4.36.0 revision was uploaded on 5 December 2026.
  - **Score:** on the paper's Mathlib test set, Recall@16 is 63.5%, against 35.1% for ReProver retrained by the same authors. Their ground-truth definition differs slightly from LeanDojo's (Table 2).
  - **Licences:** the training code is Apache-2.0. The model card states no licence. The training data comes from [ntp-toolkit's `hammer` branch](https://github.com/cmu-l3/ntp-toolkit/tree/hammer), whose repository has no licence file.

**Lean search engines for English questions.** Each uses a general text model, not a Lean-trained retriever:

- **[LeanExplore](https://arxiv.org/html/2506.11085v1):** bge-base-en-v1.5 over names, docstrings and English statements written by Gemini, fused with BM25+ and PageRank.
- **[LeanSearch v2](https://arxiv.org/abs/2605.13137):** Qwen3-Embedding-8B with Qwen3-Reranker-8B. A reasoning mode adds large language models at query time.
- **[Lean Finder](https://github.com/delta-lab-ai/lean-finder):** a model fine-tuned on generated questions that imitate what users ask. Its weights total about 16 GB, and its README requires a GPU with 16 GB of memory.

### Dependency data available

[Physlib City](https://github.com/Sudo-RR/Physlib-knowledge-graph), Apache-2.0 since 5 December 2026, has a Lean exporter (`scripts/native-lean-metadata.lean`). It reads the elaborated environment and records, for each declaration:
- its signature and exact source range;
- the constants its type uses;
- the constants its value or proof uses.

Its published snapshot covers Physlib, PhyslibAlpha and QuantumInfo at Physlib `22985cd1281c`, Lean v4.36.0 and Mathlib `fc4f59e577fe`:

| What | Count |
| --- | ---: |
| Declarations | 35,807 |
| Type references | 1,193,415 |
| Value references | 2,497,711 |

These are reference records, not unique edges.

That snapshot was built on GitHub-hosted runners, from Mathlib's and Physlib's prebuilt caches. [ADR 0002](0002-upstream-build-caches.md), as proposed, does not allow PhysRAG's own records to be built that way.

## Decision

Proposed:

### 1. One model slot per kind of query

- **Text slot,** for English. It serves `research` mode and the English parts of `duplicate_check`.
  - **Model:** a general text model.
  - **First candidates:** bge-small-en-v1.5, the CPU baseline §5.2 requires, and jina-embeddings-v2-base-code as the code-aware alternative.
  - **Representation, version 1:** deterministic: kind, name, the name split into words, module, docstring and signature, cut at a fixed bound.
- **Goal slot,** for Lean goals. It serves `proof` mode.
  - **Model:** a Lean-trained premise selector.
  - **First candidate:** LeanHammer's selector at a pinned revision, with premises and goals printed in its training format. The LeanDojo retriever is evaluated beside it as the reference baseline.
- **Duplicate checks** use lexical and structural search plus both slots. Development-split results decide the mix.
- **Separate indexes.** Each model has its own index, tagged with its model and representation version. Spaces are never mixed (§5.2).

### 2. Hybrid ranking first

Each mode fuses three rankings by reciprocal rank fusion (§6.2):
- lexical BM25 (the ADR 0003 engine);
- the slot's dense ranking;
- bounded expansion over exact type and value edges.

A reranker and graph expansion stay switchable, so §10.2 can measure each.

### 3. The graph comes from the elaborated environment

Declaration records, `USES_IN_TYPE` and `USES_IN_BODY` edges come from an exporter ported from Physlib City into PhysRAG's `extractor/` directory (§11). It runs only in the isolated worker, on environments built from source (ADR 0002). [result-graph](https://github.com/PierreSenellart/result-graph) (Apache-2.0) serves as an independent cross-check for inventory reconciliation (Q01).

The same export supplies:
- graph expansion and importance scores;
- Q06 labels, from the premises an accepted change used;
- training pairs, if decision 5 is ever triggered.

### 4. What a model must meet

Any model, in either slot, must meet all of these:

- **Licence:** permissive, and stated on the model card or confirmed in writing by its authors.
- **Pinned:** by repository revision, with every file checked by SHA-256 before use.
- **Safe to load:** weights in safetensors or ONNX, never pickle. No code from the model's repository runs (no `trust_remote_code`).
- **Runs anywhere:** query-time inference runs on a CPU on Linux, macOS and Windows, because offline local use serves the same bundle (§6.1). ONNX Runtime is preferred. PyTorch is allowed for building indexes and for training.
- **Recorded:** its name, revision, files, dimensions, pooling, normalisation, maximum tokens, query and document prefixes, and published training-data cutoff.

### 5. Training our own models is gated, not planned

PhysRAG trains or fine-tunes a model only when all of these hold:
- development-split results show the hybrid missing Q05 or Q06, overall or on a stratum;
- a GPU budget is approved (§14);
- every data and weight licence involved is clear.

The order is then:
1. fine-tune the goal-slot selector on Physlib, starting from the Apache-2.0 base model if LeanHammer's weights remain unlicensed;
2. only after that, consider one model for both English and goals.

Training data must meet these rules:
- It comes only from commits before the development split starts: 1 June 2026 under rules v1.
- It never includes a benchmark task, its answer, or text derived from either (§10.1).
- Its provenance is recorded, and models are retrained for each supported Lean version.

### 6. Choosing among candidates

Each slot is decided by development-split results only:
- **Text slot:** the Q05 metrics, Hit@10 and MRR@10.
- **Goal slot:** Q06's Recall@20.

Results carry paired bootstrap intervals. Before the run, the maintainers set the smallest gain that justifies a larger or slower model. Among candidates within that margin of the best, prefer lower p95 query latency, then the smaller index. The result is recorded in a superseding ADR with the raw results, as for ADR 0003.

## Options considered

- **The LeanDojo retriever as the only model.** Rejected:
  - It takes proof states only, and no source evaluates it on English questions.
  - It was trained on a 2024 Mathlib and has not been updated since July 2024.
  - It is beaten on its own task, as Context shows.
  - Its 1,472 dimensions would make a 1.72 GB float32 index for Physlib and Mathlib, computed from baseline A's 292,240 declarations. A 384-dimension model needs 449 MB.

  It stays as the goal slot's reference baseline.
- **One general text model for every mode.** Not chosen.
  - LeanHammer and ReProver both needed training on Lean data to handle goals.
  - None of the sources found evaluates an untrained general model on goal queries.

  The text slot's model run on goal queries remains an ablation.
- **A large language model at query time,** as in LeanSearch v2's reasoning mode. Not in v1:
  - §6.1 allows no hosted LLM dependency, and §5.2 allows no mandatory paid inference.
  - It could become a later optional mode, clearly labelled.
- **Lean Finder.** Not chosen: its weights need a GPU with 16 GB of memory, which fails the CPU rule in decision 4.
- **Generated English descriptions for every declaration,** as LeanExplore, LeanSearch and Lean Finder use. §5.2 allows them only as optional, labelled and cached. Not in the first evaluation; they are a planned ablation (§10.2).
- **Training our own model now.** Not chosen:
  - There is no benchmark yet to show a gain, and no GPU budget.
  - The training-data tool and LeanHammer's weights have no stated licence.

## Consequences

- **Stage 2** ports the exporter into `extractor/`. The work is to:
  - list every constant of the target modules, and report any it cannot record (Q01);
  - add the §5.1 fields: kind, docstring, attributes, visibility, universe parameters and axioms, plus flags for instances and auxiliary constants;
  - add a printing mode in LeanHammer's format;
  - make its output deterministic;
  - read imports from the environment, not from source text;
  - add one adapter per supported Lean version, tested in CI (§4.3);
  - package it as a Lean project with a fixture and tests.
- **Stage 3** implements both slots and the fusion behind ADR 0003's interfaces, and runs the decision 6 evaluation.
- **A dense prototype runs before Stage 2.** It uses the declarations baseline A reads from source text, to measure embedding throughput, index size and exact-scan latency on the real corpus. It publishes nothing and does not choose the model.
- **Questions for upstream:**
  - the licence of LeanHammer's model weights;
  - the licence of ntp-toolkit, before PhysRAG reuses its code.
- **Threat model.** Model files become a new fetched input. The first change that fetches one adds a threat entry with the controls in decision 4.
- **Upkeep.** The goal slot must match each supported Lean version. PhysRAG pins one selector revision per toolchain. Which revisions may count toward test-split results waits on the training-cutoff rule, which the benchmark rules do not yet set ([benchmarks/README.md](../../benchmarks/README.md#not-yet-decided)).
