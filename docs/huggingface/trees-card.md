---
license: apache-2.0
library_name: lightgbm
tags:
  - lean4
  - mathlib
  - physlib
  - learning-to-rank
---

# PhysRAG ranked-lookup trees

The trained LightGBM trees [PhysRAG](https://github.com/Sudo-RR/PhysRAG)'s ranked lookup uses
(ADR 0007), its default once they are fetched. Three files:

- `choose.txt`: trees choosing which candidates go to the cross-encoder;
- `order.txt`: trees ordering the candidates, with the cross-encoder's scores;
- `ranker.json`: their ID.

`physrag dense fetch --model ranked-trees` downloads them and checks each against the SHA-256
PhysRAG pins.

## Training

- **Index:** the index of 28 December 2026 (Mathlib `58f6e1ab`), with use counts and
  Qwen3-Embedding-0.6B vectors.
- **`choose.txt`:** as shipped in run 52556828562, with the cross-encoder
  gte-reranker-modernbert-base over 30 candidates.
- **`order.txt`:** trained on the 631 development queries, the 995 second-set queries and
  generated questions at weight 0.2, from the saved runs 52636602599 and 52556828562.
- **Never trained on** the evaluation sets below.

## Evaluation

Strict MRR@10, frozen trees, each set scored once:

| Set | Plain combined search | Ranked lookup | Gain (95% interval) |
| --- | ---: | ---: | ---: |
| Unseen Mathlib queries (1,000) | 60.7 | 67.7 | +7.0 (5.3 to 8.6) |
| Unseen Physlib queries (932) | 70.9 | 76.6 | +5.6 (4.1 to 7.2) |
| LeanExplore Bench test split (2,560, its second use) | 63.8 | 71.4 | +7.7 (6.7 to 8.7) |

## Limits

- Trained on Mathlib questions, before PhyslibFrontier was indexed; how well they order
  Frontier's declarations is not measured.
- The ranked lookup needs about 5.4 GB of memory at its peak, against about 1 GB for the plain
  search.
- Full records: `experiments/EXPERIMENT-LOG.md` and `experiments/ranked-lookup/README.md` in
  PhysRAG's repository.
