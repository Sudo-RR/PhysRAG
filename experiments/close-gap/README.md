# Closing the gap to LeanExplore: fast tests

Status: plan written on 29 December 2026, before any of these was run. **These are fast tests, to see whether each idea is worth
pursuing. None of them is a final answer.**

**Why.** On [1,000 new Mathlib queries](../fresh-queries/README.md) LeanExplore scored 72.6 and PhysRAG's `--combined` 61.5
(strict MRR@10). If PhysRAG ordered its own candidates as LeanExplore did wherever it held the answer, it would score 72.9; if it
found every answer LeanExplore found, 67.7. Answers without a description scored 56.0, those with one 62.6.

| Step | Idea | Fast test |
|---|---|---|
| 1 | **How much a declaration is used,** counted in Mathlib's source | A signal of the learned ranker (step 2) |
| 2 | **The tenth round's learned ranker, with what it lacked:** use counts, an order-aware match of query and statement, a match of query and name in order, and the form of the query | Trained on the tenth round's questions; scored on the benchmark's 640 development queries and on the 1,000 new queries, against the same ranker without the new signals and against `--combined` |
| 3 | **A larger search model:** Qwen3-Embedding-0.6B (Apache-2.0), LeanExplore's, over each declaration's description and text | Its speed on a runner first; then how often the answer is in its first 50, against bge-small over the same texts |
| 4 | **Descriptions written by a free model** (gpt-oss-20b), for declarations without one | Its speed and its descriptions beside LeanSearch's first; then whether the reranker orders as well with them |

**Rules.**
- The new queries were scored once already. These tests use them again, so a gain on them is a second look, not an unseen
  result. A result worth pursuing gets a new set of queries.
- Nothing is tuned on the new queries: settings are those of the tenth round. Training questions that share an answer with them
  are left out.
- "Encouraging" means a gain whose 95% interval is above zero on both query sets, or for step 3 a clear rise in answers found.
- The index is that of 26 December 2026, the tenth round's. The new queries were drawn from that of 28 December, so a few
  answers may be missing from it; the count is reported, and every arm is scored on the same index.
