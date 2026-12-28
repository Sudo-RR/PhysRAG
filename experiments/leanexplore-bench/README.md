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

## Result, 26 December 2026

[Run 51989886876](https://github.com/Sudo-RR/PhysRAG/actions/runs/51989886876); index `sha256:5ac14a3f0fb8`, Mathlib `e54eebe85d97`. 618 of the 640 queries have an answer in it.
The next round ran both arms again on the same index: 639 of 640 answers were the same, and so were both scores.

| System | Score | 95% | Formal | Names and keywords | Natural language | Real questions | First hit right | In first 10 |
|---|---|---|---|---|---|---|---|---|
| Lumen (designed on these queries) | 92.6 | 90.8 to 94.3 | 94.0 | 94.4 | 98.0 | 84.0 | 90.3% | 96.6% |
| Lean Finder | 84.2 | 81.8 to 86.6 | 89.3 | 86.2 | 91.9 | 69.4 | 78.6% | 93.0% |
| LeanSearch | 73.7 | 70.9 to 76.4 | 77.2 | 72.0 | 82.1 | 63.4 | 62.5% | 91.4% |
| Octo Search | 68.8 | 65.9 to 71.6 | 66.7 | 71.9 | 80.9 | 55.8 | 57.8% | 89.2% |
| LeanExplore | 50.6 | 47.6 to 53.5 | 28.6 | 71.4 | 61.7 | 40.5 | 38.0% | 71.9% |
| **PhysRAG, rerank** | **45.2** | 41.7 to 48.7 | 48.3 | 53.0 | 47.2 | 32.3 | 38.9% | 55.6% |
| **PhysRAG, standard** | **36.2** | 33.0 to 39.4 | 39.4 | 46.0 | 34.4 | 25.1 | 27.3% | 55.6% |
| BM25 | 31.7 | 28.9 to 34.8 | 49.8 | 40.6 | 20.4 | 16.1 | 23.1% | 51.7% |

- The reranker adds 9.0 points (6.8 to 11.3). It can't add answers, only reorder the first 10.
- PhysRAG's right answer is in its first 50 for 71.4% of queries, so finding candidates is a limit as well as ordering them.
- The published runs keep only 10 hits a query, so they have no figure at 50.
- PhysRAG's results and BM25's weren't graded for extra answers, unlike the other engines'. Both are lower bounds.

## Second round: keyword search added, and 50 re-ranked

Status: plan written on 2026-12-26, before this round was scored. It was chosen after seeing the first result, on the same
640 queries, so a gain here still has to be confirmed on the test split.

- `keyword`: BM25 over the index's text of each Mathlib declaration, split into words and symbols as the benchmark's own
  BM25 does, a name counting three times.
- `combined`: the first 50 of `standard` and of `keyword`, joined by reciprocal rank fusion (constant 60), first 50 kept.
- `combined rerank50`: those 50, in the reranker's order. **This is the arm being tested.**
- `rerank50`: the first 50 of `standard`, in the reranker's order. It shows which change did the work.

An exact name is answered as before in every arm. No setting is tuned.

**Pass mark.** `combined rerank50` beats `rerank` (45.2) by at least 5 points, with a 95% interval above zero. Otherwise
this line of work stops. The time to re-rank is reported, since the search must run on a laptop.

### Result of the second round, 26 December 2026: passed

[Run 51990939279](https://github.com/Sudo-RR/PhysRAG/actions/runs/51990939279), the same index; every query's hits are
in [run2.jsonl](run2.jsonl). `python bench.py report development.jsonl rerank run2.jsonl <published runs>` prints the tables.

| Arm | Score | 95% | Against `rerank` | First hit right | In first 10 |
|---|---|---|---|---|---|
| **`combined rerank50`** | **52.7** | 49.3 to 56.0 | **+7.5** (5.3 to 9.7) | 43.4% | 70.5% |
| `rerank50` | 50.4 | 46.9 to 53.7 | +5.1 (3.3 to 7.1) | 41.9% | 66.2% |
| `rerank` | 45.2 | 41.7 to 48.7 | | 38.9% | 55.6% |
| `combined` | 38.7 | 35.5 to 42.0 | -6.5 (-8.9 to -4.1) | 29.4% | 59.5% |
| `standard` | 36.2 | 33.0 to 39.4 | -9.0 (-11.2 to -6.8) | 27.3% | 55.6% |
| `keyword` | 32.0 | 29.2 to 34.9 | -13.2 (-16.2 to -10.2) | 22.0% | 52.5% |

- Most of the gain is from re-ranking more. Keyword search adds 2.3 to that (1.0 to 3.7).
- Against LeanExplore's published run (50.6) the difference is +2.1 (-1.6 to 5.9): no clear difference.
- **Time:** 0.16 s for each re-ranked declaration on a GitHub runner, so about 8 s for 50, for Mathlib alone.
- **Fewer re-ranked,** worked out afterwards from the same hits, so exploratory: 10 give 47.6, 20 give 50.8, 30 give 51.8.
- The answer is in the combined 50 for 75.0% of queries, which is as far as re-ranking them could go.
- The gain was measured on the queries that suggested the change. It is not confirmed on the test split.

The lookup has it as `--combined`, which re-ranks 30 since 27 December 2026 ([docs/lookup.md](../../docs/lookup.md#combined-search)).

## Third round: plain-English descriptions

Status: plan written on 2026-12-26, before this round was scored.

**Why.** On the same 640 queries, `combined rerank50` misses the first 10 for 189. In 160 of those the answer never
reaches the 50 candidates. When under 20% of a query's words are in the answer's text, it finds 23% in 10 and Lean
Finder 88%. Only 29% of Mathlib's rows have a doc comment, while LeanSearch and LeanExplore search a description of
each declaration, written by a language model.

**Descriptions.** LeanSearch v2's, for Mathlib v4.28.0-rc1
([Apache-2.0](https://huggingface.co/datasets/FrenzyMath/lsv2-mathlib-v4.28.0-rc1-jsonl) at `c5f07cc71d42`, by SHA-256):
the short name and the description. They are joined to the index by full name; a row without one keeps its place in the
other searches. They are embedded by the lookup's own model, bge-small-en-v1.5. None is committed.

- `combined rerank50`: the second round's arm, run again. **The baseline.**
- `described rerank50`: a third ranking, by the descriptions' vectors, joins the other two (first 50 of each, the same
  fusion, first 50 kept), and the reranker reads the description and then the usual text. **The arm being tested.**
- `described rerank50, code read`: the same 50, but the reranker reads the usual text only.
- `described`: those 50, not re-ranked. `descriptions alone`: the new ranking by itself.
- `unboosted rerank50`: the baseline without the namespace boost. A separate question, with no part in the pass mark.

**Pass mark.** `described rerank50` beats the baseline by at least 5 points, with a 95% interval above zero.

**Known in advance.** The model that wrote three of the four buckets saw LeanExplore's descriptions, which may favour
any description. The real questions don't have that bias, so their score is reported beside the total.

### Result of the third round, 26 December 2026: passed

[Run 51997284980](https://github.com/Sudo-RR/PhysRAG/actions/runs/51997284980), index `5ac14a3f0fb8`; every query's hits
are in [run3.jsonl](run3.jsonl). 201,126 of 252,347 Mathlib rows have a description. The baseline's hits equal the second
round's for all 640 queries. `python bench.py report development.jsonl "combined rerank50" run3.jsonl <published runs>`
prints the tables.

| Arm | Score | 95% | Against the baseline | First hit right | In first 10 | In 50 |
|---|---|---|---|---|---|---|
| **`described rerank50`** | **65.6** | 62.4 to 68.7 | **+12.9** (9.9 to 15.8) | 58.3% | 79.1% | 84.7% |
| `described rerank50, code read` | 54.9 | 51.6 to 58.1 | +2.2 (1.0 to 3.6) | 44.2% | 75.6% | 84.7% |
| `unboosted rerank50` | 52.8 | 49.4 to 56.1 | +0.1 (-0.0 to 0.3) | 43.6% | 70.3% | 75.2% |
| `combined rerank50`, the baseline | 52.7 | 49.3 to 56.0 | | 43.4% | 70.5% | 75.0% |
| `described`, not re-ranked | 42.4 | 39.1 to 45.6 | -10.3 (-13.1 to -7.6) | 32.3% | 65.8% | 84.7% |
| `descriptions alone` | 38.6 | 35.4 to 41.8 | -14.1 (-17.9 to -10.3) | 31.4% | 53.8% | 66.1% |

- **By bucket,** `described rerank50` against the baseline: formal +1.5 (-3.1 to 6.1), names and keywords +16.7 (10.5 to
  23.2), natural language +22.1 (15.8 to 28.7), real questions +11.1 (5.4 to 17.0), which reach 46.4.
- **Where the gain comes from:** most of it needs the reranker to read the description. The third search alone, with the
  reranker still reading code, gives +2.2.
- **Against the hosted engines:** 15.0 above LeanExplore (11.6 to 18.4), no clear difference from Octo Search (-3.3, -6.6
  to 0.3), 8.1 below LeanSearch (4.8 to 11.4) and 18.6 below Lean Finder (15.4 to 21.9). On real questions Octo Search is
  still 9.4 ahead (3.4 to 15.5).
- **Fewer re-ranked,** worked out afterwards from the saved orders: 10 gives 56.9, 20 gives 62.9, 30 gives 64.6.
- **A possible loss:** queries that are a single name fell by 8.6 (0.0 to 18.8; 32 queries).
- The namespace boost makes no difference once 50 are re-ranked.
- These are the queries that suggested the change, and the descriptions cover Mathlib only. It is not confirmed on the
  test split or for Physlib, and the lookup does not have it (the fourth round changes that).

## Fourth round: descriptions without vectors

Status: plan written on 2026-12-26, before this round was scored.

**Why.** Embedding the descriptions takes a laptop over an hour, and PhysRAG publishes no files. Most of the third
round's gain needed the reranker to read them, so a keyword search may be enough to find the answers.

**Arms,** each with the best 20 re-ranked, as `--combined` then did, and the reranker reading the description and the text:

- `read only`: the searches of `--combined`, unchanged.
- `one keyword index`: the keyword search's texts gain the descriptions.
- `two keyword indexes`: a keyword search of the descriptions alone is a third ranking.

**Rule.** The third round's arm at 20 re-ranked gives 62.9. The best of these arms is built into `--combined` if it is
no more than 2 points below that; otherwise the vectors are. The arms are chosen on the queries that they are scored on.

### Result of the fourth round, 26 December 2026

[Run 52001628827](https://github.com/Sudo-RR/PhysRAG/actions/runs/52001628827), the same index; every query's hits are in
[run4.jsonl](run4.jsonl). **By the rule, `one keyword index` is built into `--combined`, and no vectors are needed.**

| Arm, 20 re-ranked | Score | 95% | Against the vectors | In first 10 |
|---|---|---|---|---|
| **`one keyword index`** | **64.7** | 61.4 to 67.9 | +1.8 (0.0 to 3.6) | 76.6% |
| The third round's, with vectors | 62.9 | 59.5 to 66.1 | | 74.7% |
| `two keyword indexes` | 62.8 | 59.5 to 66.2 | -0.1 (-1.7 to 1.6) | 73.3% |
| `read only` | 55.0 | 51.5 to 58.5 | -7.9 (-10.2 to -5.6) | 66.1% |

`one keyword index` by bucket: formal 60.3, names and keywords 76.2, natural language 75.9, real questions 46.1.

## Fifth round: training the search model on Lean queries

Status: plan written on 2026-12-26, before this round was scored. A pilot.

**Why.** bge-small-en-v1.5 (33 million parameters) has never been trained for Lean. In the shipped `--combined`, a right
answer is in the first 10 for 76.6% of queries, against 89% to 93% for Octo Search, LeanSearch and Lean Finder.

**Training pairs.** 50,000 Mathlib declarations, each with one query, drawn at random from the 105,193 usable.
- The queries are made from [Math2Vec](https://huggingface.co/datasets/uw-math-ai/Math2Vec-embedding-dataset)
  (Apache-2.0, at `91f4a6b09d9e`) by a program, without a language model: about 35% a rephrased statement, 15% its
  conclusion, 15% words of the name, 15% keywords and 20% a Lean statement without its name, or its goal.
- The text is what `--combined` gives its reranker: LeanSearch's description, then the index's text. For 30% the
  description is left out, as Physlib's declarations have none.
- **Kept out:** every declaration that is an answer, of any grade, to a development or test query (2,841). Of the test
  queries only those names are read. LeanExplore's descriptions, which the query writer saw, aren't used.

**Training.** Each query must pick its own text out of the 64 in its batch, where groups of up to 8 share a module (InfoNCE,
temperature 0.02). One pass, AdamW, rate 2e-5, no dropout on attention, on one free runner. Nothing is tuned.

**Arms.** All of Mathlib's texts are embedded again, in at most 256 tokens. An exact name is answered as before.
- `shipped`: `--combined` with descriptions, as the fourth round built it. **The baseline.**
- `untrained`: the search by meaning uses vectors of the texts with descriptions, by the model as published. **The control:**
  it shows what the new texts give without training.
- `trained`: the same, with the trained model. **The arm being tested.**
- `untrained alone` and `trained alone`: those vectors, without keywords or reranker.

**Pass mark.** `trained` beats `shipped` by at least 3 points with a 95% interval above zero, and beats `untrained` with a
95% interval above zero. If it fails, but `trained alone` beats `untrained alone` by at least 5 points, a longer
training may still be worth it. Otherwise this line of work stops.

**Known in advance.** Declarations close to a benchmark answer, such as its additive twin, can still be trained on. Few
queries here look like the real questions. These are the queries that suggested the change.

### Result of the fifth round, 27 December 2026: missed the pass mark

[Run 52025056347](https://github.com/Sudo-RR/PhysRAG/actions/runs/52025056347), the same index; every query's hits are in
[run5.jsonl](run5.jsonl). Training took 2 h 50 min for 50,000 pairs, in one job.

| Arm | Score | 95% | Against `shipped` | First hit right | In first 10 | In 50 |
|---|---|---|---|---|---|---|
| **`trained`** | **66.4** | 63.3 to 69.5 | **+1.8** (0.2 to 3.4) | 59.5% | 78.6% | 83.9% |
| `untrained` | 64.9 | 61.7 to 68.0 | +0.2 (-1.7 to 2.2) | 58.0% | 77.3% | 84.5% |
| `shipped`, the baseline | 64.7 | 61.4 to 67.9 | | 58.0% | 76.6% | 83.4% |
| `trained alone` | 50.8 | 47.5 to 54.0 | -13.9 (-16.8 to -11.0) | 42.0% | 67.8% | 79.4% |
| `untrained alone` | 43.4 | 40.2 to 46.6 | -21.2 (-24.3 to -18.3) | 35.3% | 59.7% | 75.5% |

- **Both parts of the mark were missed:** the gain is under 3 points, and against `untrained` it is +1.5 (-0.0 to 3.1).
- **The search itself improved:** `trained alone` beats `untrained alone` by 7.4 (4.5 to 10.3), above the 5 points set for
  thinking a longer training worth it. Most of that is on formal queries, +19.9 (13.8 to 26.1).
- **Little of it reaches the final order.** The first 20, which the reranker orders, hold an answer for 79.5% of queries,
  against 77.7% in `shipped`.
- **By bucket,** `trained` against `shipped`: natural language +5.3 (2.2 to 9.0), names and keywords +3.5 (0.5 to 6.9), real
  questions +0.4 (-2.5 to 3.6), formal -2.2 (-5.4 to 0.9).

## Sixth round: training the reranker

Status: plan written on 2026-12-27, before this round was scored. A pilot.

**Why.** In `trained`, an answer is in the 20 that the reranker orders for 79.5% of queries, but first for 59.5%. The reranker
(gte-reranker-modernbert-base, 150 million parameters) has never been trained for Lean.

**Training groups.** Each is a query, its own declaration and 5 wrong ones, with the texts that the reranker reads.
- The queries are made as in the fifth round, from usable declarations that the search model was not trained on. The same
  benchmark answers are left out as answers to train on; they can still appear among the wrong ones.
- The wrong ones are drawn at random from the first 20 of `trained`'s search, the ones the reranker must tell apart.
  Some will be right answers that nobody labelled, so the target gives them a little weight (label smoothing 0.1).
- For 30% of groups every description is left out.

**Training.** The last 8 of 22 layers and the head, to fit one free job; AdamW, rate 2e-5, 8 groups a step, one pass. There
are 6,400 groups, which leaves some room under 5 hours at the speed of a small run (0.41 a second). Nothing is tuned.

**Arms.** The same first 20 as in run5.jsonl, put in the trained reranker's order: `trained, new reranker`, **the arm being
tested**, and `shipped, new reranker`.

**Pass mark.** `trained, new reranker` beats `trained` (66.4) by at least 3 points, with a 95% interval above zero.

**Known in advance.** The most any order of those 20 can score is 79.5, or 77.7 for `shipped`. These are the queries that
suggested the change.

### Result of the sixth round, 27 December 2026: failed, the trained reranker is worse

[Run 52107930305](https://github.com/Sudo-RR/PhysRAG/actions/runs/52107930305); every query's hits are in
[run6.jsonl](run6.jsonl). All 6,400 groups were trained on, in 3 h 15 min.

| Arm | Score | 95% | Against `trained` | First hit right | In first 10 |
|---|---|---|---|---|---|
| **`trained, new reranker`** | **63.6** | 60.4 to 66.7 | **-2.8** (-4.6 to -1.1) | 56.2% | 77.7% |
| `trained`, the baseline | 66.4 | 63.3 to 69.5 | | 59.5% | 78.6% |
| `shipped, new reranker` | 62.3 | 59.0 to 65.5 | -4.1 (-6.5 to -1.9) | 55.2% | 75.8% |

- **The loss is on real questions:** -8.0 (-11.8 to -4.5), 7 queries better and 35 worse. The other buckets have no clear
  change: names and keywords -3.1 (-6.4 to 0.1), natural language -0.9 (-3.8 to 2.0), formal +0.7 (-3.4 to 4.9).
- **It did learn its training task:** on 200 held-out groups the MRR rose from 81.1 to 86.0. Those queries are made by the
  same program as the training ones, so they didn't show the loss. The likely cause is that none of them is like a real
  question; this run doesn't prove it.
- The two rerankers ordered the same 20 results for every query, so only the order differs.
- The shipped reranker stays. More training on these queries isn't worth trying.

## Seventh round: reranking more than 20

Status: plan written on 2026-12-27, before this round was scored.

**Why.** In the earlier rounds, reranking 50 scored 1.9 and 2.7 points more than 20. Neither the shipped descriptions with one
keyword index nor the trained search has been measured beyond 20.

**Arms.** `shipped` and `trained` from run5.jsonl, with the first 20, 30, 40 or 50 put in the shipped reranker's order.
At 20 they must repeat the fifth round's 64.7 and 66.4.

**Rule.** For `shipped`, a deeper setting is worth proposing if it beats 20 with a 95% interval above zero. Of those, the
smallest within 0.5 points of the best is proposed. Otherwise 20 stays. The cost, in seconds a result, is reported with it.

**Known in advance.** Three depths are compared with 20, without a correction for that. These are the development queries.

### Result of the seventh round, 27 December 2026: 30 is worth proposing

[Run 52137975375](https://github.com/Sudo-RR/PhysRAG/actions/runs/52137975375); every query's hits are in
[run7.jsonl](run7.jsonl). At 20, both arms repeat the fifth round's order for all 640 queries.

| Reranked | `shipped` | Against 20 | In first 10 | `trained` | Against 20 | In first 10 |
|---|---|---|---|---|---|---|
| 20 | 64.7 | | 76.6% | 66.4 | | 78.6% |
| **30** | **66.0** | **+1.4** (0.3 to 2.6) | 78.9% | 66.9 | +0.4 (-0.3 to 1.3) | 79.8% |
| 40 | 66.0 | +1.3 (0.2 to 2.6) | 79.4% | 66.7 | +0.3 (-0.6 to 1.2) | 80.6% |
| 50 | 65.9 | +1.2 (-0.0 to 2.5) | 79.7% | 66.6 | +0.2 (-0.8 to 1.2) | 81.1% |

- **By the rule, 30 is proposed for `shipped`.** 40 and 50 add nothing to the score: 50 against 30 is -0.2 (-0.8 to 0.5).
- An answer is in the first 10 more often at every step: for `shipped`, +2.3 (0.9 to 3.8) at 30 and +3.1 (1.4 to 5.0) at 50.
  This wasn't part of the rule.
- **Time:** 0.22 s a result on a GitHub runner, so 10 more take about 2.2 s for each library.
- With the trained search, no depth has a clear effect on the score.

## Eighth round: larger rerankers

Status: plan written on 2026-12-27, before this round was scored.

**Why.** LeanSearch scores 73.7 with 8-billion-parameter models that weren't trained on Lean, against 66.0 here with a reranker
of 150 million. Training that reranker made it worse. Is its size the limit?

**Arms.** The same first 30 of `shipped` for every arm, so only the order changes.
- `shipped at 30`, from [run7.jsonl](run7.jsonl): gte-reranker-modernbert-base, 150 million parameters. **The baseline.**
- `shipped, 0.6B`: Qwen3-Reranker-0.6B (Apache-2.0), not trained further.
- `shipped, 4B`: Qwen3-Reranker-4B (Apache-2.0), not trained further.

**How they run.** Qwen's published weights, turned into 8 bits by llama.cpp `b13735`, which also runs them, so 4B fits a free
runner. Before scoring, six pairs are checked against the published weights: no score may differ by more than 0.1. A pair's
score is how sure the model is of "yes" against "no", with its authors' prompt. The instruction in it names Lean and Mathlib;
it was written once and not tuned. A text longer than 512 tokens is cut.

**Rule.**
- `shipped, 0.6B` is worth proposing if it beats the baseline by at least 3 points, with a 95% interval above zero.
- `shipped, 4B` is too slow to ship. If it passes the same mark and 0.6B doesn't, size is a limit, and a graphics card, a
  shared server or a smaller model taught by it are the ways on. If neither passes, larger rerankers aren't the way on.
- The cost, in seconds a result, is reported for both.

**Known in advance.** The most any order of those 30 can score is 81.4. One small model was tried on one query to test the
script. These are the development queries that suggested the change.

### Result of the eighth round, 27 December 2026: 4B passes the mark, 0.6B fails

[Run 52154745931](https://github.com/Sudo-RR/PhysRAG/actions/runs/52154745931); every query's hits and scores are in
[run8-0.6B.jsonl](run8-0.6B.jsonl) and [run8-4B.jsonl](run8-4B.jsonl). On the six check pairs the 8-bit scores were within
0.001 (0.6B) and 0.018 (4B) of the published weights'.

| Arm | Score | 95% | Against `shipped at 30` | First hit right | In first 10 | Seconds a result |
|---|---|---|---|---|---|---|
| **`shipped, 4B`** | **69.9** | 66.8 to 72.9 | **+3.8** (1.5 to 6.1) | 61.9% | 81.2% | 6.8 |
| `shipped at 30`, the baseline | 66.0 | 62.8 to 69.2 | | 59.1% | 78.9% | 0.2 |
| `shipped, 0.6B` | 63.8 | 60.7 to 66.9 | -2.3 (-4.6 to 0.1) | 53.9% | 80.6% | 0.9 |

| Gain over `shipped at 30` | Formal | Names and keywords | Natural language | Real questions |
|---|---|---|---|---|
| `shipped, 4B` | +7.9 (2.8 to 13.0) | -3.8 (-8.3 to 0.7) | +3.4 (-0.5 to 7.3) | +7.9 (3.2 to 12.6) |
| `shipped, 0.6B` | -0.0 (-5.0 to 5.1) | -5.6 (-10.7 to -0.6) | -1.5 (-5.7 to 2.6) | -1.9 (-6.7 to 2.6) |

- **By the rule,** 0.6B isn't proposed, and size is a limit: 4B passes the mark where 0.6B doesn't.
- **Size alone isn't enough:** 0.6B has 4 times the baseline's parameters and orders these results no better.
- **4B is too slow to ship on a processor:** about 3.4 minutes for 30 results in one library on a GitHub runner. The runners
  differed widely in speed.
- The run was looked at twice while 4B was unfinished. Nothing was changed or stopped because of it.

## Ninth round: whole statements

Status: plan written on 2026-12-27, before this round was scored.

**Why.** Search results now give each declaration's statement. In an index of 8 December, the brackets don't match in
6,145 of 278,391 statements, mostly because extraction stopped at the `:=` of a named argument, as in `f (n := 1)`.
Extraction 3 mends that and takes comments out. The search and the reranker read the same text, so what they find can change.

**Arms.** `physrag lookup --combined` as shipped, 30 reranked, on two indexes of the same commits of Physlib and Mathlib.
- `cut statements`: the index of the earlier rounds. It must repeat round seven's 66.0. **The baseline.**
- `whole statements`: the same commits, extracted again. Only changed texts are embedded again.

**Rule.** The change is for correct results, not a better score, so it stays unless it does harm: a 95% interval wholly below
zero, or a loss of more than 1 point.

**Also measured.** How many statements are still cut, and the size of an answer with 5 hits a library, with statements and
without. `python statements.py measure` prints the first.

### Result of the ninth round, 28 December 2026: no change to the search, so whole statements stay

[Run 52191348372](https://github.com/Sudo-RR/PhysRAG/actions/runs/52191348372); every query's hits are in
[run9.jsonl](run9.jsonl).

| Arm | Score | 95% | Against `cut statements` | First hit right | In first 10 |
|---|---|---|---|---|---|
| **`whole statements`** | **66.1** | 62.8 to 69.2 | **+0.0** (-0.1 to 0.1) | 59.1% | 78.8% |
| `cut statements`, the baseline | 66.0 | 62.8 to 69.2 | | 59.1% | 78.9% |

- The baseline repeats round seven's hits exactly, for all 640 queries. One query does better with whole statements, one worse.
- **Statements cut short:** 6,254 of 283,545 before, 38 after, by brackets that don't match. 36 of the 38 are Physlib's,
  longer than the limit of 1,500 characters, and end in `…`. The other 2 ran to the next declaration, which was mended
  after this run.
- **Size:** for 5 hits from each of 3 libraries, the median answer grows from 4,681 to 7,328 bytes, or 185 bytes a hit.
- Making the index again took 194 s, as 7,060 texts had changed.

## Tenth round: a learned ranker over a wider list

Status: plan written on 2026-12-28, before this round was scored.

**Why.** Right answers are found and then dropped. The 30 that `shipped` reranks hold one for 81.4% of queries. Its 50, with the
first 50 of the fifth round's `untrained` vectors, hold one for 88.0%, but fusing them by the fixed formula gained 0.2 points.
Part of that rise is only that the list is longer. Lumen chooses among its candidates with small decision trees.

**Candidates.** The first 100 each of the search by meaning, the keyword search and the search by the fifth round's vectors of
the texts with descriptions (`untrained`: the published model). About 170 for each query.

**Trees** (LightGBM 4.7.0, MIT; LambdaRank, 200 rounds of 15 leaves, rate 0.05; nothing is tuned):
- The first set chooses the 30 to rerank, from ranks, scores, words shared with the name, statement and description, the kind,
  and the form of the query. It never sees which declaration it is.
- The second set puts those 30 in their final order, from the same features and the reranker's score.

**Training questions.** PhysRAG's own tuning queries for Mathlib (567 before the test split's answers are taken out) and 4,000
made by the fifth round's program from declarations that it didn't use, less those over the lookup's 1,000 characters. The two kinds weigh the same. A question is left out if
any answer to it is an answer, of any grade, to a development or test query. Of the test queries only those names are read. The
benchmark's own queries are not trained on, though its rules would allow the development ones.

**Arms,** on the earlier rounds' index:
- `shipped`: `--combined`, 30 reranked. It must repeat the seventh round's 66.0. **The baseline.**
- `trees`: **the arm being tested.**
- `chosen, reranker's order`: the same 30 without the second set of trees, to show which set did the work.

**Pass mark.** Both must hold: the 30 chosen hold an answer for at least 84.4% of queries, and `trees` beats `shipped` by at
least 3 points, with a 95% interval above zero.

**Then the test split, once.** This rule is fixed now, whatever the development result:
- If the mark is passed, `trees` is the system that is frozen and run on the 2,560 test queries, with `shipped` beside it as a
  reference. If not, `shipped` is frozen and run alone.
- The score is reported whatever it is, beside the published runs scored by the same code. Nothing is changed after it.
- It is a lower bound until PhysRAG's ungraded results are graded by the paper's rules. That step is separate.

### Result of the tenth round, 28 December 2026: missed the pass mark

[Run 52199435085](https://github.com/Sudo-RR/PhysRAG/actions/runs/52199435085) on the earlier rounds' index; every query's hits
are in [run10.jsonl](run10.jsonl).

| Arm | Score | 95% | Against `shipped` | First hit right | In first 10 | In the 30 reranked |
|---|---|---|---|---|---|---|
| **`trees`** | **68.6** | 65.5 to 71.7 | **+2.6** (0.8 to 4.3) | 61.4% | 81.2% | 85.3% |
| `chosen, reranker's order` | 67.9 | 64.8 to 70.9 | +1.8 (0.6 to 3.2) | 60.3% | 82.7% | 85.3% |
| `shipped`, the baseline | 66.0 | 62.8 to 69.2 | | 59.1% | 78.9% | 81.4% |

- **The mark had two parts.** The 30 chosen hold an answer for 85.3% of queries, over the 84.4% asked. The gain is 2.6 points,
  under the 3 asked. So the ranker isn't proposed, and by the rule above `shipped` goes to the test split, alone.
- **The gain is real but small.** The first trees, which choose the 30, give most of it. The second add 0.7 (-0.8 to 2.3).
- **By bucket,** `trees` against `shipped`: formal +3.8 (-0.7 to 8.3), real questions +3.3 (-0.1 to 6.9), natural language +2.4
  (-0.3 to 5.4), names and keywords +0.7 (-2.1 to 3.5). None is clear by itself.
- `shipped` repeats the seventh round's hits for all 640 queries.
- **What went wrong on the way:** the run's last step stopped, before anything was scored, because 10 training questions had the
  ID of another. Those 20 of 4,531 were left out, and the step was run again on a laptop, in 22 s, from the run's artifacts.

## Final run: the test split, once

Status: written on 2026-12-28, before any test query was run.

**System, frozen.** `physrag lookup --combined` as `main` ships it (30 reranked, whole statements), on the ninth round's index:
Mathlib `e54eebe85d97` of December 2026. Its Mathlib hits are scored. The run starts only if 64 development queries give
exactly the ninth round's hits.

**Queries.** All 2,560 of the test split, once. Until now only the names of its answers were read, to keep them out of training.
A query longer than the lookup's 1,000 characters counts as a miss.

**Comparison.** The authors' published runs, scored by the same code on the same queries. The score is reported whatever it is,
first as it stands, then after grading. The headline is the graded one. Nothing is changed and run again.

**Grading,** as the paper asks of a new engine, by `grading.py`:
- Graded: results in the first ten, before the first known answer, that have the same name and module in the benchmark's
  snapshots of Mathlib of January and July 2026, as its own answers must. Exact-name queries aren't graded.
- The judge is Claude Opus 5.5, the paper's, seeing the query, the known answers and 400 characters of each candidate, in name
  order. It isn't told that an engine is being tested, or which. A 2 or 3 becomes an answer, for every engine.
- The authors' instructions to their judge aren't public. Ours use their published grade scale.
- **The judge is tested first,** on up to 100 development queries whose grades are known. It must accept at least 75% of the
  answers that the benchmark accepts, and reject at least 90% of the results that the benchmark's judge must have rejected.
  Otherwise nothing is graded and only the ungraded score is given.
- All of it may use 1.5 million tokens. Queries are graded in a random order, and what the cap leaves ungraded is a miss.

**Known in advance.**
- PhysRAG was designed on the development queries, as Lumen was. The hosted engines weren't.
- PhysRAG's index is five months newer than the benchmark's Mathlib, so renamed answers are misses. The hosted engines' indexes
  have other dates too.
- PhysRAG's makers grade its results, as Lumen's did. The prompt and every grade are kept here for others to check.

**The judge's test, 28 December 2026: passed, narrowly.** Written before any score on the test split was seen. On 100 development
queries it accepted 97 of 100 answers that the benchmark accepts, and rejected 273 of 302 results that the benchmark's judge
must have rejected (90.4%). It gave a 3 to 2 of those 302. It used 183,788 tokens. The tasks and grades are in
`grading-check-tasks.jsonl` and `grading-check-grades.jsonl`.
- So it is a little more generous than the benchmark's judge, and that favours PhysRAG, the only engine it grades.
- A strict score, which adds only the 3s, is therefore reported beside the headline, as well as the ungraded one.

### Result of the final run, 28 December 2026

[Run 52285552238](https://github.com/Sudo-RR/PhysRAG/actions/runs/52285552238), after 64 of 64 development queries gave the ninth
round's hits. Every query's hits are in [run-test.jsonl](run-test.jsonl) and every grade in [grades-test.jsonl](grades-test.jsonl).

| System | Ungraded | **Graded, the headline** | 95% | Against PhysRAG | Strict |
|---|---|---|---|---|---|
| Lumen (designed on the development queries) | 92.5 | 92.8 | 91.9 to 93.6 | +25.2 (23.7 to 26.7) | 92.5 |
| Lean Finder | 83.4 | 83.9 | 82.6 to 85.0 | +16.3 (14.6 to 17.9) | 83.4 |
| LeanSearch | 73.6 | 74.4 | 73.0 to 75.7 | +6.8 (5.2 to 8.5) | 73.6 |
| Octo Search | 67.0 | 67.7 | 66.2 to 69.2 | +0.1 (-1.6 to 1.8) | 67.1 |
| **PhysRAG** | **63.9** | **67.6** | 66.1 to 69.1 | | **64.4** |
| LeanExplore | 48.4 | 49.0 | 47.5 to 50.5 | -18.6 (-20.3 to -16.8) | 48.4 |
| BM25 | 31.4 | 32.1 | 30.7 to 33.6 | -35.5 (-37.1 to -33.7) | 31.4 |

"Ungraded" means without PhysRAG's own grading; that column equals the paper's Table 6 for the other six.

| PhysRAG | Formal | Names and keywords | Natural language | Real questions | First hit right | In first 10 |
|---|---|---|---|---|---|---|
| Ungraded | 63.0 | 79.7 | 73.6 | 39.2 | 55.8% | 78.2% |
| Graded | 65.3 | 82.9 | 77.5 | 44.6 | 59.5% | 82.0% |

- **The cap stopped the grading** at 585 of 1,095 queries (3,231 of 5,890 candidates), after 1469503 tokens with the judge's test. The
  rest count as misses. If the ungraded queries are like the graded ones, a random sample, full grading would give about 70.5,
  or 64.6 counting only 3s. That is an estimate, not a result.
- **How much of the graded gain is real is uncertain.** The judge accepted 7.0% of the candidates, near the 7.7% of the authors'
  first round. But in its test it also accepted 9.6% of results that the authors' judge must have rejected. So part of the gain,
  and possibly much of it, can be generosity. Only 27 of the 227 added answers are 3s.
- **What can be claimed:** PhysRAG is above LeanExplore and BM25, and below LeanSearch, Lean Finder and Lumen, by every one of
  the three scores. Against Octo Search it is level on the graded score, and 3.1 (1.4 to 4.9) behind ungraded and 2.7 (1.0 to
  4.4) behind on the strict one, so "level with Octo Search" needs the grades to be trusted.
- **Development against test:** 66.1 fell to 63.9 ungraded, most of it on real questions (46.4 to 39.2). The hosted engines fell
  by 0.1 to 2.2.
- 89 of the 2,560 queries have no answer in PhysRAG's index, which is newer than the benchmark's Mathlib.
- The test split has now been used. A later score on it is no longer from unseen queries, and must say so.
