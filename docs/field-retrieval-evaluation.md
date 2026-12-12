# Independent docstring retrieval — 11 December 2026

The independent docstring union raises MathlibQR candidate recall@200 by 6.13 percentage points (95% interval +4.05 to +8.46), but shows no reliable MRR gain on either tuning or external queries. Docstrings alone perform worse. The 24-query cross-encoder control also shows no reliable MRR gain. This completed experiment adds an independent docstring embedding channel to the existing combined BGE-small representation. All candidate searches cover the complete eligible V2 corpus. It does not alter production retrieval or use agent labels for tuning.

## Corpus and controlled methods

[Sealed configuration](../experiments/final-retrieval/field-config.json) pins the 358,711-row V2 index, model and query-vector digests. Independently embed the stripped docstring alone for every nonempty eligible docstring: 111,723 rows (31.1% of the index). Rows without docstrings have no vector in that channel; they remain available in the combined channel. No declaration name, signature or contextual text is added to docstrings. BGE-small-en-v1.5 uses its checked official ONNX/tokenizer, 384 dimensions, CLS and L2 normalization, documented query prefix, 512 tokens, batch one and two CPU threads.

| Method | Candidate selection and final order |
| --- | --- |
| A | Existing combined vectors; cosine then existing namespace ordering |
| B | Independent docstring vectors; cosine then the same namespace ordering |
| C | Alternate A/B candidates, deduplicate under one shared total budget; combined-score namespace ordering |
| D | Full-corpus raw maximum cosine across the two channels; namespace ordering |
| E | C's 200 candidates, all cross-encoded with the pinned FP32 GTE model, on 24 predeclared tuning queries |

Candidate recall@50/100/200 measures membership before final ordering, under the same total budget for every method. MRR and Hit@k use the final order of the 200-candidate pool. E is a 200-candidate reranking control, not a separately rerun 50/100-candidate quality experiment. An uncapped union of A's 200 and B's 200 is a separate ceiling with up to 400 candidates; it is never called fixed-budget recall@200. No weights or parameters were fitted to the observed misses.

The first gate reproduced the frozen V2 baseline: tuning MRR@10 0.4794 and 799/932 targets in the 200 candidates. The six tuning files total 932 queries. MathlibQR is external ([LeanSearch-v2, Apache-2.0](https://github.com/frenzymath/LeanSearch-v2)), pinned at `94f4888cbaf9`, with all nonempty query styles and explicit absent-target accounting. Neither is newly independent held-out validation. Intervals use 2,000 paired bootstrap resamples, seed 20261211; MathlibQR variants are clustered by target.

## Tuning

932 queries, 931 with an accepted target in the corpus; 1 missing target units. 840 queries have an accepted target with a nonempty docstring. All-query metrics retain missing targets as misses.

| Method | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 932 | 0.4794 | 37.1% | 62.3% | 69.2% | 79.3% / 82.4% / 85.7% |
| B | 932 | 0.4215 | 32.7% | 55.5% | 63.7% | 73.8% / 77.0% / 79.5% |
| C | 932 | 0.4815 | 37.6% | 62.4% | 69.3% | 80.7% / 84.5% / 86.4% |
| D | 932 | 0.4783 | 37.1% | 62.7% | 70.6% | 79.6% / 84.2% / 86.8% |

Corpus-covered queries only:

| Method | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 931 | 0.4799 | 37.2% | 62.4% | 69.3% | 79.4% / 82.5% / 85.8% |
| B | 931 | 0.4220 | 32.8% | 55.5% | 63.8% | 73.9% / 77.1% / 79.6% |
| C | 931 | 0.4820 | 37.6% | 62.5% | 69.4% | 80.8% / 84.6% / 86.5% |
| D | 931 | 0.4788 | 37.2% | 62.7% | 70.7% | 79.7% / 84.3% / 86.9% |

Changes against A (all queries):

| Method | MRR change (95% interval) | Recall@200 change (95% interval) | Recovered A candidate misses |
| --- | --- | --- | ---: |
| B | -0.0579 (-0.0824 to -0.0341) | -0.0622 (-0.0848 to -0.0408) | 31 |
| C | +0.0021 (-0.0009 to +0.0051) | +0.0064 (-0.0075 to +0.0204) | 24 |
| D | -0.0011 (-0.0194 to +0.0167) | +0.0107 (-0.0021 to +0.0236) | 25 |

Uncapped up-to-400-candidate union ceiling: 830/932 (89.1%); this spends a larger budget.

Missing target units: `over-tree-7ef080d876`.

## MathlibQR external

946 queries, 892 with an accepted target in the corpus; 11 missing target units. 637 queries have an accepted target with a nonempty docstring. All-query metrics retain missing targets as misses.

| Method | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 946 | 0.2997 | 23.8% | 38.5% | 43.3% | 51.6% / 55.7% / 59.1% |
| B | 946 | 0.2198 | 16.9% | 28.9% | 33.5% | 39.3% / 42.9% / 46.7% |
| C | 946 | 0.3008 | 23.8% | 38.6% | 43.7% | 56.8% / 60.8% / 65.2% |
| D | 946 | 0.3094 | 23.8% | 39.5% | 47.5% | 55.4% / 60.5% / 64.8% |

Corpus-covered queries only:

| Method | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 892 | 0.3178 | 25.2% | 40.8% | 46.0% | 54.7% / 59.1% / 62.7% |
| B | 892 | 0.2331 | 17.9% | 30.6% | 35.5% | 41.7% / 45.5% / 49.6% |
| C | 892 | 0.3191 | 25.2% | 40.9% | 46.3% | 60.2% / 64.5% / 69.2% |
| D | 892 | 0.3281 | 25.2% | 41.9% | 50.3% | 58.7% / 64.1% / 68.7% |

Changes against A (all queries):

| Method | MRR change (95% interval) | Recall@200 change (95% interval) | Recovered A candidate misses |
| --- | --- | --- | ---: |
| B | -0.0799 (-0.1142 to -0.0428) | -0.1237 (-0.1830 to -0.0617) | 88 |
| C | +0.0012 (-0.0005 to +0.0029) | +0.0613 (+0.0405 to +0.0846) | 69 |
| D | +0.0097 (-0.0083 to +0.0295) | +0.0571 (+0.0352 to +0.0812) | 69 |

Uncapped up-to-400-candidate union ceiling: 647/946 (68.4%); this spends a larger budget.

Missing target units: `CategoryTheory.FundamentalGroupoid`, `CliffordAlgebra.Rel`, `Lists'`, `Nat.Partrec.Code`, `Nat.RecursiveIn`, `ONote`, `ProbabilityTheory.PMF.instFunLike`, `RegularExpression`, `SimplicialObject.Augmented.ExtraDegeneracy`, `T4Space.of_paracompactSpace_t2Space`, `instAlgebraCliffordAlgebra`.

## Query categories and reranking

| Query file/style | Queries | A MRR | B MRR | C MRR | D MRR | A recall@200 | C recall@200 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| external:q1a_lean | 199 | 0.2969 | 0.1603 | 0.2987 | 0.3138 | 55.8% | 66.8% |
| external:q1b_latex | 200 | 0.2032 | 0.1333 | 0.2032 | 0.2106 | 45.5% | 51.0% |
| external:q1c_natural | 199 | 0.2914 | 0.2826 | 0.2930 | 0.3341 | 64.3% | 67.3% |
| external:q2_slogan | 197 | 0.2743 | 0.2082 | 0.2756 | 0.2923 | 60.4% | 69.5% |
| external:q3_nickname | 128 | 0.5355 | 0.3900 | 0.5367 | 0.4679 | 81.2% | 82.0% |
| external:q4_special_case | 23 | 0.1391 | 0.0932 | 0.1391 | 0.1801 | 26.1% | 26.1% |
| tuning:known-answers | 42 | 0.5651 | 0.4114 | 0.5651 | 0.5118 | 90.5% | 90.5% |
| tuning:mathlib-100 | 37 | 0.3379 | 0.5417 | 0.3379 | 0.5359 | 91.9% | 91.9% |
| tuning:mathlib-1000 | 101 | 0.4217 | 0.5314 | 0.4215 | 0.5356 | 89.1% | 92.1% |
| tuning:mathlib-overview | 235 | 0.4863 | 0.3440 | 0.4918 | 0.4452 | 81.7% | 83.0% |
| tuning:mathlib-undergrad | 190 | 0.3292 | 0.2287 | 0.3300 | 0.2966 | 69.5% | 72.1% |
| tuning:physlib-api-maps | 327 | 0.5845 | 0.5430 | 0.5863 | 0.5791 | 95.7% | 94.2% |

The predeclared 24-query reranking subset (compare every method on these same queries):

| Method | Queries | MRR@10 | Hit@1 | Hit@5 | Hit@10 | Candidate recall@50 / 100 / 200 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 24 | 0.5535 | 37.5% | 79.2% | 83.3% | 87.5% / 87.5% / 91.7% |
| B | 24 | 0.4319 | 33.3% | 58.3% | 58.3% | 75.0% / 87.5% / 87.5% |
| C | 24 | 0.5465 | 37.5% | 79.2% | 83.3% | 87.5% / 87.5% / 91.7% |
| D | 24 | 0.4469 | 33.3% | 58.3% | 70.8% | 87.5% / 87.5% / 95.8% |
| E | 24 | 0.5490 | 41.7% | 70.8% | 83.3% | 87.5% / 87.5% / 91.7% |

E versus A MRR change -0.0045, paired 95% interval -0.1128 to +0.0997. E versus C isolates cross-encoding of the same candidate pool: MRR change +0.0025, 95% interval -0.1049 to +0.1057. This small subset cannot establish a full-query or agent benefit. Recovered query IDs and every per-query rank, candidate membership and miss are retained in the raw results.

## Local resource cost

Docstring indexing took 3629.8 seconds for 111,723 documents. Additional vector/row files occupy 172,500,568 bytes. 78 documents reached the 512-token limit; this is an upper bound on truncated documents, since exact-length inputs also count. The independent vectors are FP32; no weights or generated indexes are in Git.

Evaluation took 2942.0 seconds, including the 24 rerankings and external query embedding. Process lifetime peak working set was 3672.8 MiB; it includes the index, model and array copies. The committed process snapshot records embedding memory observed during the run, not an isolated model-only allocation.

| Candidate selection | Median seconds | P95 seconds |
| --- | ---: | ---: |
| A | 0.030371 | 0.051879 |
| B | 0.009447 | 0.016651 |
| C | 0.040002 | 0.066458 |
| D | 0.051086 | 0.079673 |

The 24 cross-encoder calls took 2818.4 seconds in total. Candidate timings exclude query embedding and final namespace ordering; ten warmups are omitted. C/D timings include both channel searches; D conservatively also includes their separate top-k overhead. Embedding jobs overlapped earlier in the run; these are descriptive host measurements, not controlled hardware speed ratios.

## Interpretation

The union recovers 24 tuning candidate misses but loses 18; externally it recovers 69 query variants but loses 11 at the same 200-candidate budget. This is useful evidence of complementary candidate information, not sufficient evidence to change default ranking. Further field expansion stops in this pass; a future bounded candidate/ranking experiment needs fresh validation rather than another tuning loop. Assess candidate recovery separately from final ranking: a recovered declaration does not automatically improve MRR, and an uncapped union does not demonstrate fixed-budget improvement. The paired results above support only this specific docstring channel and these previously used tuning/external queries. They do not establish savings for a reasoning agent or Frontier. No production channel, encoder, reranker or server default was changed.

[Raw results](../experiments/final-retrieval/results/fields/evaluation.json), [incremental query log](../experiments/final-retrieval/results/fields/queries.jsonl), [embedding ledger](../experiments/final-retrieval/results/fields/embedding.json), [runner](../experiments/final-retrieval/field_recall.py) and [reproduction commands](../experiments/final-retrieval/README.md).
