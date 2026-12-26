# How well does PhysRAG's lookup do on LeanExplore Bench?

Status: plan written on 2026-12-26, before any query was scored.

**Benchmark.** [LeanExplore Bench](https://arxiv.org/abs/2612.00494) (Asher and Pellegrino, 2026; data
[CC BY 4.0](https://huggingface.co/datasets/project-numina/lean-explore-bench) at `b57a1b2d03d9`). Only its 640
**development** queries are used, 160 in each of four buckets. The test split is not run.

**System.** The lookup in `src/physrag/lookup` over the daily rebuild's index, as it stands. The Mathlib group's hits
are scored. Nothing is tuned.
- `standard`: `physrag lookup`.
- `rerank`: the same first 10, reordered by the pinned reranker, as `physrag lookup --rerank` does.

**Measure.** The benchmark's own: MRR@10 in each bucket, and the plain mean of the four as the score. An answer graded 2
or 3 is a hit. A failed query, or an answer the index lacks, is a miss. Success@1, @10 and @50 are also given. Intervals
are 95%, from 10,000 resamples of the queries in each bucket.

**Comparison.** The authors' published runs, scored by the same code on the same 640 queries.

**Limits, known in advance.**
- Correct answers were labelled from other engines' results. PhysRAG's own weren't graded, so its scores are lower bounds.
- The index follows Mathlib daily, so an answer renamed since July 2026 is a miss. The number missing is reported.
- Physlib and PhyslibFrontier are not covered, and neither is the Writer's `find_declaration`.
- Lumen was designed on these 640 queries, so its score here is flattering.
