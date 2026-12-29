# The ranked lookup

Status: plan written on 29 December 2026, before the ranked lookup was trained or scored on a real index.

**What it is.** `physrag lookup --ranked DIR` (also `mcp` and `serve`): the [fast tests](../close-gap/README.md) of steps 1 to 3,
built into the lookup.
- **Candidates** for each library from four searches: by meaning (bge-small), by keyword (with Mathlib's descriptions), their
  fusion as `--combined` makes it, and by meaning with **Qwen3-Embedding-0.6B** over each declaration's description and text, if
  the index holds its vectors (`physrag dense update --large`).
- **Signals** of each candidate, from `physrag.lookup.ranker`: where each search placed it, its scores, words it shares with the
  query, **how often its name is used** in the sources (`uses.npy`, which every index now holds), **order-aware matches** of the
  query with its statement and name, and the form of the query.
- **Trees** (LightGBM): the first choose 30 for the reranker, the second order them with the reranker's scores too.

**Qwen through PhysRAG's own runtime.** Run by onnxruntime, Qwen3-Embedding-0.6B's 8-bit export (onnx-community, of the Apache-2.0
model) scored 76.8 on step 3's sample, against 78.5 run by llama.cpp and 67.4 for bge-small on the same texts; on plain English 73.7,
against 79.2 and 65.0 ([run 52544005063](https://github.com/Sudo-RR/PhysRAG/actions/runs/52544005063)). It is run one text at a
time: the 8-bit model scales activations over a whole batch, so a vector would otherwise depend on its batch (cosine 0.94 between the
same text alone and batched). One text at a time it embeds 4.2 texts a second on a runner, so all of Mathlib and Physlib, about
360,000 texts, take about 72 minutes on 20 runners, once; an update embeds only new texts.

**Tonight's run** (`.github/workflows/ranked-train.yml`, from 22:00):
1. Qwen's vectors of every row of the index of 28 December 2026, in parallel, then that index built again at the same commits with
   use counts and those vectors.
2. Training questions as in the tenth round (PhysRAG's own tuning queries and 4,000 made from Math2Vec's views), less any that
   share an answer with a benchmark query or a new query. Their signals are read through the lookup's own code.
3. The trees, trained as in the tenth round: LambdaRank, 200 rounds of 15 leaves, nothing tuned.
4. `--combined` and the ranked lookup answer the benchmark's 640 development queries and the 1,000 new queries, each through the
   code a user runs. Scored by strict MRR@10, with LeanExplore's results on the new queries beside them.

**Known in advance.** The new queries have been used twice, so their score is not unseen; a new set is needed for that. The
development queries were developed on. The ranked lookup is trained on Mathlib questions only; on Physlib it is untested.
**Nothing changes the default:** `--combined` stays the lookup's best until a result on unseen queries says otherwise.

## Result, 29 December 2026 (run 52556828562)

Strict MRR@10 out of 100, 95% intervals from the bootstrap. Both sets had been seen before.

| | `--combined` | ranked | LeanExplore |
|---|---|---|---|
| LeanExplore Bench development, 640 | 66.1 (62.8 to 69.2) | **70.0** (66.9 to 73.0) | not run |
| First set of new queries, 1,000 | 61.5 (58.9 to 64.1) | **66.9** (64.4 to 69.3) | 72.6 (70.2 to 74.9) |

- Ranked minus combined: +3.9 (1.9 to 6.0) on development, +5.3 (3.6 to 7.1) on the new queries.
- On the new queries, by kind: statement 71.4 → 83.7, need 67.6 → 73.2, name 61.4 → 62.4, words 45.7 → 48.2.
- **Plain English barely moved,** though Qwen alone lifted it from 65 to 79 on the sample in close-gap step 3. Why is not
  yet known.
- The gap to LeanExplore went from 11.1 to 5.7 points.

The second set of new queries (run 52556836392), unseen by the trees, scored `--combined` 63.4 (60.9 to 65.9) against
LeanExplore 74.2 (71.8 to 76.6), a gap of 10.8 (8.2 to 13.5). `ranked-second.yml` scores the ranked lookup on it.

### On the second set, unseen (run 52614155101)

| | `--combined` | ranked | LeanExplore |
|---|---|---|---|
| All 1,000 | 63.4 (60.9 to 65.9) | **68.0** (65.7 to 70.4) | 74.2 (71.8 to 76.6) |
| Statement | 70.8 | 80.3 | 81.0 |
| Need | 66.3 | 73.6 | 80.7 |
| Name | 65.7 | 66.2 | 70.0 |
| Words | 50.9 | 52.1 | 65.3 |

Ranked minus combined: +4.6 (3.0 to 6.3). `--combined` scored 63.4 here exactly as in run 52556836392, so the two runs
agree. Answer in the first 50: ranked 91.1%, LeanExplore 84.6%. The gap to LeanExplore went from 10.8 to 6.2 points,
nearly all of what remains in plain English and mid-proof searches.

## Next: more training questions (ranked-retrain.yml)

On the development queries the ranked lookup puts the right answer first in 397, 2nd to 10th in 139, 11th to 50th in
35, and misses it in 69 (35 of them real questions); it orders 75 worse than `--combined`. So ordering, not finding,
is the main loss. The trees were trained on 4,537 questions, mostly one style made from Math2Vec views. This run trains
them again on the same index with 16,000 made questions plus the first set of 1,000 new queries, and scores them on the
development queries and the second set. Only the training questions change.
