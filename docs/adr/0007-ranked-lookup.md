# ADR 0007: A ranked lookup, with a larger model and trained trees

- **Status:** Accepted
- **Date:** 2026-12-29
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §6.2, §6.3, §8.3

## Context

On 1,000 new Mathlib queries, written by a free model and scored by strict MRR@10, PhysRAG's `--combined` scored 61.5 and
LeanExplore's hosted search 72.6 ([experiments/fresh-queries](../../experiments/fresh-queries/README.md)). Fast tests on
29 December 2026 ([experiments/close-gap](../../experiments/close-gap/README.md)):
- **Trees over the searches' signals,** with how often a name is used and order-aware matches of query and statement: 61.0 to 65.0
  on the new queries, 66.0 to 68.6 on LeanExplore Bench's development queries. Those queries had been seen before.
- **Qwen3-Embedding-0.6B** (Apache-2.0) found plain-English answers far more often than bge-small over the same texts: 73.7 against
  65.0 MRR@10 on a sample of Mathlib, run by onnxruntime ([experiments/ranked-lookup](../../experiments/ranked-lookup/README.md)).
- ADR 0004 chose bge-small for the lookup's text slot, and ADR 0005 a CPU-only lookup on the user's machine.

## Decision

Proposed: `--ranked DIR`, a lookup that is not the default.
1. **Candidates** from the search by meaning, the keyword search, their fusion, and Qwen3-Embedding-0.6B's vectors, if the index
   holds them.
2. **Signals and trees** as `physrag.lookup.ranker` defines them; LightGBM (MIT) reads the trees.
3. **Index:** every index counts how often each name is used. `physrag dense update --large` adds Qwen's float16 vectors, one text at
   a time, as the 8-bit model's vectors otherwise depend on their batch.
4. **The default changes** only if the ranked lookup beats `--combined` on queries it has never seen, by a mark set before it is
   scored, and only by a further decision of the maintainer.

## Options considered

- **Qwen in place of bge-small:** worse for Lean statements on the sample (66.5 against 73.0), so it joins the searches instead.
- **Qwen run by llama.cpp:** 1.7 points better on the sample, but a second runtime, not a Python package; onnxruntime is PhysRAG's.
- **A hosted judge, as LeanExplore uses:** paid and remote; out of scope for a free local lookup.

## Consequences

- **Size:** about 730 MB more for an index with Qwen's vectors, 614 MB for the model and, with LightGBM, SciPy in the `dense`
  extra.
- **Time:** a query embeds with a 0.6B model too, and reranks 30 per library as `--combined` does. The first `--large` update
  takes about 24 hours on one runner, or 72 minutes on 20 with `--large-seed`.
- **Trees are a trained model.** Publishing them, and choosing where, is the maintainer's decision; until then `DIR` is a local
  folder the user trusts (threat model T25).
- **Physlib and Frontier** are untested: the trees were trained on Mathlib questions.
