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

## Stages, 29 December 2026 (run 52635057808)

Where the trained ranked lookup (run 52556828562) puts the best right answer, strict, over queries whose answer is in the
index and not answered by exact name: 608 development queries, 995 of the second set. Each search alone is ranked to 1,000
over all of Mathlib. "Reranker" orders the 30 the first trees chose by the cross-encoder alone.

| MRR@10 | bge-small | Qwen 0.6B | keywords | first trees | reranker | final | answer in the 30 (ceiling) |
|---|---|---|---|---|---|---|---|
| Development, all | 37.7 | 50.4 | 44.0 | 65.7 | 70.9 | **72.4** | 91.1% |
| natural language | 36.7 | 68.9 | 49.4 | 73.1 | 82.6 | 83.6 | 96.2% |
| names and keywords | 45.4 | 56.5 | 55.0 | 74.0 | **80.6** | 78.3 | 98.6% |
| real questions | 25.3 | 39.3 | 26.5 | 46.5 | 52.0 | 52.4 | 77.9% |
| formal | 43.7 | 36.8 | 45.8 | 69.7 | 68.6 | **75.4** | 92.1% |
| Second set, all | 34.4 | 39.7 | 45.2 | 60.2 | 65.9 | **68.1** | 89.0% |
| words | 22.6 | 42.3 | 36.2 | 43.6 | **54.4** | 52.4 | 79.2% |
| statement | 41.1 | 31.2 | 58.6 | 75.1 | 71.6 | **80.4** | 93.6% |
| name | 39.3 | 39.5 | 47.6 | 58.1 | 65.9 | 65.9 | 90.6% |
| need | 34.8 | 45.7 | 38.4 | 64.0 | 71.7 | 73.6 | 92.8% |

- **Qwen does transfer.** Alone on all of Mathlib it scores 50.4 on development (68.9 on natural language), not the 78.5
  of the 10,000-row sample: the sample had a thirtieth of the look-alikes. The final order beats Qwen alone on every kind.
- **Finding is not the limit; ordering the 30 is.** The answer is among the 30 reranked for 91.1% of development queries,
  but MRR@10 is 72.4. Only 4.3% are lost choosing the 30 (9.7% of real questions).
- **The second trees combine badly by kind.** The cross-encoder alone beats the final order on names and keywords (80.6
  against 78.3) and on the second set's words (54.4 against 52.4); the final order wins on formal and statement queries.
- **Real questions** are the weakest kind: for 12.3% no search has the answer in its first 100.

## Offline: recombining what is already computed (run 52636602599, `offline.py`)

`dump.py` saved, for 631 development and 995 second-set queries, every candidate's signals, the first trees' scores and
the cross-encoder's scores for the first 100. `offline.py` tries other second stages on them in minutes, on a laptop.
Strict MRR@10 over the same queries for every row; `--combined`-style exact-name queries are left out, so the shipped row
is 69.9 here against 70.0 in the full report.

| Second stage | Development | Second set |
|---|---|---|
| Shipped trees, 30 reranked | 69.9 | 68.0 |
| Cross-encoder alone | 68.4 | 65.9 |
| z(cross-encoder) + 0.6 z(first trees), weight chosen on development | 71.1 | 67.7 |
| Same trees, 100 reranked | 69.4 | 68.3 |
| Lumen-like trees (63 leaves, feature fraction 0.8, 600 rounds), made questions | about 71 on a partial run | about 67 |
| Trees on benchmark-style queries, 5-fold on development plus the second set | 70.3 to 71.3 | |
| Trees on development plus 0.2 × made questions, scored on the second set | | 68.5 to 69.7 |

- **Recombining the same signals gains about 1 to 1.5 points,** at best. Reranking 100 instead of 30 gains nothing.
- **So the cross-encoder limits the score.** The answer is among the 30 for 91% of development queries, yet no use of its
  scores with the other signals orders them much better. The next test is a stronger cross-encoder on the same lists.

## Other cross-encoders, 30 December 2026 (run 52646632588)

The 30 candidates the shipped cross-encoder reads, for each development query, were scored by three other open
cross-encoders on a standard runner, in their own environment (`pairs.py`, `score_pairs.py`, pinned revisions), and put
through `offline.py`. Strict MRR@10.

| Cross-encoder | Alone | Trees, 5-fold on development | Median s for 30 | Queries |
|---|---|---|---|---|
| **gte-reranker-modernbert-base, shipped (149M)** | **68.4** | **70.4** | ONNX, about 6.6 per 30 in earlier runs | 631 |
| granite-embedding-reranker-english-r2 (150M) | 61.4 | 67.1 | 16.9 (PyTorch, float32) | 631 |
| bge-reranker-v2-m3 (568M) | 60.0 (shipped: 71.5 on the same) | 66.2 (shipped: 72.5) | 28.2 | 315 of 631 |
| mxbai-rerank-base-v2 (494M) | still running when the design was frozen | | slowest of the three | |

**Neither finished model beats the shipped one, and both are slower.** The shipped cross-encoder stays.

## Final evaluation: plan, fixed on 30 December 2026 before the third set existed

**What is frozen.**
- The index: `ranked-index` of run 52556828562 (the index of 28 December 2026, Mathlib `58f6e1ab`, with use counts and
  Qwen3-Embedding-0.6B vectors).
- The first trees and the cross-encoder: as shipped in run 52556828562 (`choose.txt`, gte-reranker-modernbert-base, 30).
- The second trees: `offline.py final`, trained on the 631 development queries, the 995 second-set queries and the made
  questions at weight 0.2, from the saved runs 52636602599 and 52556828562. The workflow prints their digests.
- The code: this branch at the commit that adds `ranked-final.yml`.

**The set:** the third set of new Mathlib queries (run 52646757430), drawn with seed 20261230, leaving out every declaration
of the benchmark, MathlibQR, PhysRAG's query sets and the first two sets. Its queries were fixed by the run before any
system's answers were read. It is scored once.

**What is reported:** strict MRR@10 with a 95% interval, Success@1, Recall@10 and Recall@50 (each query has one answer),
by kind, for `--combined`, the frozen ranked lookup and LeanExplore's live search.

**Criteria, fixed now.**
1. **The ranked lookup is better than `--combined`** if the 95% paired interval of its MRR@10 gain lies above zero.
2. **No material loss on Lean statements:** on statement queries, the interval of the ranked lookup's difference from
   `--combined` must not lie wholly below −2.
3. **Plain English improves:** on words queries, the ranked lookup's MRR@10 is above `--combined`'s.
4. **Against LeanExplore:** reported as measured, with the paired interval. The target of 74 to 75 is a target, not a mark.

Passing these lets the maintainer consider making the ranked lookup the default; it does not change it.

### Result, 30 December 2026

Criteria 1 to 3 are met on the third Mathlib set (run 52737330527): `--combined` 60.7, ranked **67.7**, +7.0 (5.3 to 8.6).
The same trees on new Physlib queries (run 52737337655): 70.9 against **76.6**, +5.6 (4.1 to 7.2); and on the benchmark's
test split, its second use (run 52748703816): 63.8 against **71.4**, +7.7 (6.7 to 8.7). LeanExplore could not be asked:
its site was down. Full tables, by kind of query, in [EXPERIMENT-LOG.md](../EXPERIMENT-LOG.md#phase-7-29-to-30-december).

## CPU cost, 30 December 2026 (run 52648922069, `speed.py`)

One standard GitHub runner: 4 CPUs, 16 GB. 40 development queries after one warm-up, each answered as `physrag lookup`
does: all three libraries, five hits each, 30 reranked in each library.

| | `--combined` | ranked lookup |
|---|---|---|
| Median seconds a query | 17.7 | 18.8 |
| 95th percentile | 30.6 | 23.7 |
| Time to open | 24.3 s | + 0.6 s |

- **Memory:** 1.0 GB peak after opening the index and models for `--combined`; 5.2 GB peak after answering with both, with
  the cross-encoder and Qwen loaded.
- **Disk:** the index is 1,097 MB, of which Qwen's vectors are 554 MB and bge-small's 416 MB. Models: Qwen 585 MB,
  cross-encoder 571 MB, descriptions 317 MB, bge-small 127 MB. The trees are 0.6 MB.
- **Indexing:** Qwen's vectors for all rows took about 72 minutes on 20 runners the first time (run 52556828562, `seed`);
  after that `physrag dense update --large` embeds only what changed. The other index files are built as before.
- **Where the time goes:** the cross-encoder reads 90 pairs a query, 30 in each library, in both lookups; the ranked
  lookup's extra searches and trees add about a second.

## Memory, 30 December 2026 (run 52781870698, `memory.py`)

Each search in a fresh process, opened as `physrag mcp` and `serve` open it, then 15 development queries, on a 4-CPU,
16 GB runner, with the published trees (`ranked-trees`). Peak MB: RssAnon is memory only the process holds; RssFile is
file pages, mostly the memory-mapped vectors, which the system can drop and read again; VmHWM is both.

| Search | RssAnon | RssFile | VmHWM | Open | Seconds a query |
|---|---|---|---|---|---|
| plain | 499 | 478 | 977 | 0.7 s | 0.1 |
| rerank | 2,084 | 483 | 2,431 | 0.7 s | 5.5 |
| combined | 2,383 | 553 | 2,781 | 18.7 s | 19.3 |
| ranked | 4,231 | 1,117 | 5,358 | 19.4 s | 20.7 |

Read by difference: the cross-encoder adds about 1.6 GB once loaded; Mathlib's descriptions and the keyword index about
0.5 GB (and the 18 s to open); Qwen about 1.8 GB, and its vectors about 0.55 GB of file pages. Most of the ranked
lookup's memory is the two ONNX models at run time, not the index. Tried on 31 December 2026, below: ONNX Runtime's options that keep less memory between calls save little.

## Memory with ONNX Runtime's arena off, 31 December 2026 (run 53034385362, `memory.py`)

The same script, index, trees and 15 development queries as above, plus `combined` and `ranked` with
`enable_cpu_mem_arena` and `enable_mem_pattern` off in every ONNX session (`-lean`). Another 4-CPU, 16 GB runner, so
times differ from run 52781870698's; compare within this run. Peak MB after 15 answers.

| Search | RssAnon | RssFile | VmHWM | Open | Seconds a query | Answers (SHA-256 of all 15) |
|---|---|---|---|---|---|---|
| plain | 494 | 447 | 941 | 0.5 s | 0.0 | `22b08d2f92d0` |
| rerank | 2,097 | 451 | 2,368 | 0.5 s | 2.4 | `f5a14ee6345c` |
| combined | 2,374 | 518 | 2,777 | 16.6 s | 9.2 | `6a7f2c9e84b2` |
| combined-lean | 2,382 | 518 | 2,714 | 16.3 s | 9.2 | `6a7f2c9e84b2` |
| ranked | 4,235 | 1,044 | 5,289 | 16.7 s | 10.1 | `ce61da6b6a5b` |
| ranked-lean | 4,067 | 1,044 | 5,121 | 16.6 s | 10.3 | `ce61da6b6a5b` |

- **The answers are identical,** scores included: each `-lean` digest matches its search's.
- **The saving is small:** the ranked lookup's peak falls by 168 MB (4%), combined's not at all. Speed is unchanged
  within noise.
- **Decision:** not worth a change to the defaults. The ranked lookup's memory is the models' own, so only a smaller
  or quantised model would bring it down much, which would need a new evaluation.
