# Evaluation protocol

**The split:** a query is held out when the first byte of SHA-256 of its id is odd. That gives 932 tuning and 894 held-out queries, over six files:
- `benchmarks/known-answers.yaml`;
- five in `benchmarks/query-sets/`: `mathlib-100`, `mathlib-1000`, `mathlib-undergrad`, `mathlib-overview` and `physlib-api-maps`.

**Reference figures to reproduce first:**

| Index | Split | MRR@10 | Hit@10 | Recall@200 |
| --- | --- | ---: | ---: | ---: |
| V1 `sha256:779ff9e4…` | tuning | 0.4895 | 650 (69.7%) | 808 (86.7%) |
| V1 | held out (continuity only) | 0.498 | 611 (68.3%) | 764 (85.5%) |
| V2 `sha256:d0ccf27e…` | tuning | 0.4794 | 645 (69.2%) | 799 (85.7%) |

**Commands:**

```text
python -I experiments/context-engine/evaluate.py . runs/eval-index runs/v2-index runs/vectors/tuning-vectors.npy tuning out.json
python -I experiments/graph-retrieval/latency.py <store> <cache dir> . - 300
```

**Ranking as the lookup ranks one library:** exact cosine over that library's rows, the best 200, then `namespace_first`. Answers count only in the query's own library.

**External check:** MathlibQR (Apache-2.0, `frenzymath/LeanSearch-v2` at `94f4888cbaf9`) has 849 answerable queries on V1. Measure it separately, never against published systems' figures, because their corpora and revisions differ.

**Uncertainty:** a paired bootstrap over queries, 2,000 resamples, seeded, reporting the 2.5th to 97.5th percentiles of the mean change in reciprocal rank at 10.
