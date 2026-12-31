# PhysRAG experiment log

Every retrieval experiment run on PhysRAG from 4 to 30 December 2026: what was asked, how it was measured, what came out,
and what was decided. Each entry links to the folder or report with the scripts, the per-query results and the GitHub
Actions runs, so any number here can be traced to its source and run again.

**How to read the numbers.** Unless an entry says otherwise, a score is MRR@10 out of 100. Rows that differ only in the arm
were scored on the same queries, and differences carry a 95% paired bootstrap interval. "Strict" means only the
benchmark's labelled answers count; "graded" means extra hits were judged as well. Strict and graded scores, and scores
on a sample of Mathlib against scores on all of it, are never compared with each other.

**Mistakes are recorded too.** Where a run failed because of a bug, a rule was broken, or a claim was later found wrong,
the entry says so. See [Errors and corrections](#errors-and-corrections).

## Contents

1. [Where PhysRAG stands](#where-physrag-stands)
2. [Query sets and what each has been used for](#query-sets-and-what-each-has-been-used-for)
3. [Timeline](#timeline)
4. [Phase 1, 4 to 12 December: the tiered lookup and the frozen evaluation](#phase-1-4-to-12-december)
5. [Phase 2, 24 to 26 December: what Frontier's Writers need](#phase-2-24-to-26-december)
6. [Phase 3, 26 to 28 December: LeanExplore Bench, ten rounds and one test run](#phase-3-26-to-28-december)
7. [Phase 4, 28 December: agents with and without PhysRAG](#phase-4-28-december)
8. [Phase 5, 28 to 29 December: new queries, and LeanExplore today](#phase-5-28-to-29-december)
9. [Phase 6, 29 December: four fast tests to close the gap](#phase-6-29-december)
10. [Phase 7, 29 to 30 December: the ranked lookup](#phase-7-29-to-30-december)
11. [The other systems, and what PhysRAG took from them](#the-other-systems-and-what-physrag-took-from-them)
12. [Negative results](#negative-results)
13. [Errors and corrections](#errors-and-corrections)
14. [How to reproduce](#how-to-reproduce)

## Where PhysRAG stands

Final, frozen evaluations of 30 December 2026 (7.7). Strict MRR@10 out of 100; in brackets, the 95% paired interval of
the ranked lookup's gain over `--combined` on the same queries.

| System, strict | Bench test split (2,560) | Third Mathlib set, unseen (1,000) | Physlib set, unseen (932) |
|---|---|---|---|
| PhysRAG `--combined`, shipped on `main` | 63.8 | 60.7 | 70.9 |
| **PhysRAG ranked lookup, frozen** | **71.4** (+7.7, 6.7 to 8.7) | **67.7** (+7.0, 5.3 to 8.6) | **76.6** (+5.6, 4.1 to 7.2) |
| LeanExplore, live service | not run | not run: site down (HTTP 530) | not run: site down |

Earlier, not final: development (640) `--combined` 66.1, ranked 70.0 (trees of run 52556828562); second set (1,000)
`--combined` 63.4, ranked 68.0, LeanExplore 74.2.

Published test-split scores, graded: Lumen 92.8, Lean Finder 83.9, LeanSearch 74.4, Octo Search 67.7, LeanExplore
(November) 49.0. Published development scores, from the benchmark's own runs, which were graded and so are not strictly comparable with
the rows above: Lumen 92.6, Lean Finder 84.2, LeanSearch 73.7, Octo Search 68.8, LeanExplore (November) 50.6, BM25 31.7.

## Query sets and what each has been used for

| Set | Queries | Answers | Used for | May still be called unseen? |
|---|---|---|---|---|
| PhysRAG tuning sets (`benchmarks/`) | 932 | Physlib, Alpha, Mathlib | phase 1 tuning | no |
| PhysRAG held-out sets (`benchmarks/`) | frozen by `lookup-evaluation-v1.yaml` | | phase 1, read once per fixed configuration | no |
| MathlibQR "fair" | 810 | Mathlib | phase 1 external check | no |
| LeanExplore Bench development | 640 | Mathlib | phases 3 to 7, all design choices | no |
| LeanExplore Bench test | 2,560 | Mathlib | once, 28 December 2026 (`--combined` at 30) | no |
| First set of new queries | 1,000 | Mathlib | phase 5 comparison; phases 6 and 7 development | no |
| Second set of new queries | 1,000 | Mathlib | phase 7: scored three times, then trained on in rotation | no |
| Third set of new queries | 1,000 | Mathlib | the final evaluation of phase 7, once | until it is scored |

The three new sets were written by gpt-oss-20b from Lean statements of randomly drawn Mathlib declarations, checked by
Qwen3.5-9B for fit, and fixed before any system was asked ([fresh-queries](fresh-queries/README.md)). Each draw leaves out
every declaration of the benchmark, MathlibQR, PhysRAG's own query sets and the earlier draws.

## Timeline

| Date | Experiment | Question | Outcome | Decision | Record |
|---|---|---|---|---|---|
| 5 Dec | Embedding model comparison | bge-small or bge-large? | large no better on tuning, much slower | bge-small (ADR 0004) | [report](../docs/embedding-model-comparison.md) |
| 9 Dec | Hierarchy oracle and routing | Route queries to a library part? | every router lowered MRR (best 0.488 against 0.489) | rejected | [report](../docs/hierarchical-retrieval-report.md), [scripts](hierarchical-retrieval/README.md) |
| 9 Dec | Physics overlay, graph expansion | Expand by graph or physics words? | expansion reaches answers only by adding about 200,000 candidates | rejected | same |
| 9 Dec | Cross-encoder reranking of 10 | Does gte-reranker-modernbert-base help? | held out 0.492 to 0.534; the 8-bit model is worse | shipped, `--rerank` | [audit](../docs/production-rag-audit.md) |
| 10 Dec | City declaration graph | Do graph relations lift the ranking? | statement-reference relation: held out 0.498 to 0.514; nothing on MathlibQR | kept as `physrag quality --graph`, not default | [report](../docs/graph-retrieval-report.md), [scripts](graph-retrieval/README.md) |
| 10 Dec | Subscription agent benchmark | Does PhysRAG save a Codex agent work? | 10 tasks, not shown | none | [report](../docs/subscription-agent-benchmark.md) |
| 11 Dec | Context engine V2 | Evidence packets instead of file reads? | fewer file reads; tokens per accepted answer about the same | packets shipped as an option | [scripts](context-engine/README.md), [report](../docs/context-agent-evaluation.md) |
| 11 Dec | Field retrieval | A separate docstring channel? | recall@200 +6.1 on MathlibQR, no MRR gain | not shipped | [report](../docs/field-retrieval-evaluation.md), [scripts](final-retrieval/README.md) |
| 24 Dec | Frontier search | Which search should a Writer get? | `text+ops` as good as embeddings; Loogle as good on types | text+ops proposed for the Writer | [frontier-search](frontier-search/README.md) |
| 24 Dec | Hourglass | Follow City's graph from hits? | +0.048 (0.0005 to 0.096) held out, barely over its mark | noted, not built | same |
| 25 Dec | Free agent benchmark | Does search save small agents tokens? | text search saves tokens and solves 5× the tasks; combined not shown for 9B | text search for the Writer | [free-agent](free-agent/README.md) |
| 25 Dec | `exact?` hint | Tell the Writer to try `exact?`? | closes 27% (18 to 38) of goals search missed; mark 30% | dropped | [exact-hint](exact-hint/README.md) |
| 25 Dec | Duplicate check | Warn when a lemma restates one? | 3 of 11 known duplicates, 11.7% of merged lemmas flagged | not built | [duplicate-check](duplicate-check/README.md) |
| 26 Dec | Novelty check | Is a ticket's topic in Physlib already? | meaning search passes both marks | noted | [novelty-check](novelty-check/README.md) |
| 26 Dec | Writer comparison | PhysRAG or `find_declaration`? | PhysRAG combined + descriptions better on both sets (+10.0, +27.9) | PhysRAG for the Writer | [writer-comparison](writer-comparison/README.md) |
| 26 Dec | Bench rounds 1 to 4 | Baseline, keywords, descriptions | 36.2 → 45.2 (rerank) → 52.7 (keywords, 50) → 65.6 (descriptions) → 64.7 (descriptions by keywords, no vectors) | `--combined` with descriptions shipped (PRs 45, 46) | [leanexplore-bench](leanexplore-bench/README.md) |
| 27 Dec | Bench round 5 | Train bge-small on Lean queries | 66.4, +1.8 (0.2 to 3.4); mark 3 | not shipped | same |
| 27 Dec | Bench round 6 | Train the cross-encoder | 63.6, −2.8 (−4.6 to −1.1); real questions −8.0 | rejected | same |
| 27 Dec | Bench round 7 | Rerank 20, 30, 40 or 50? | 30: 66.0, +1.4 (0.3 to 2.6); more adds nothing | 30 shipped (PR 47) | same |
| 27 Dec | Bench round 8 | Larger cross-encoders | Qwen3-Reranker-4B 69.9 (+3.8) at 6.8 s a result; 0.6B 63.8 | not shippable on a laptop | same |
| 28 Dec | Bench round 9 | Whole statements in results | no change to the search (66.1 against 66.0) | shipped for agents (PR 49) | same |
| 28 Dec | Bench round 10 | Learned trees over a wider list | 68.6, +2.6 (0.8 to 4.3); mark 3 | not shipped | same |
| 28 Dec | Bench test split, once | `--combined` on 2,560 test queries | 63.9 ungraded, 67.6 graded, 64.4 strict; level with Octo Search | | same |
| 28 Dec | Agent test of `--combined` | Small agents, grep against `find` against PhysRAG | stopped: tool presentations unequal, small models | replaced by planned A/B on real Writer tasks | [free-agent](free-agent/README.md) |
| 29 Dec | First set of new queries | PhysRAG against LeanExplore live | 61.5 against 72.6, gap 11.1 (8.6 to 13.5) | | [fresh-queries](fresh-queries/README.md) |
| 29 Dec | Fast tests 1+2: use counts and statement signals in the trees | | new queries 61.0 → 65.0 (+4.0) | build | [close-gap](close-gap/README.md) |
| 29 Dec | Fast test 3: Qwen3-Embedding-0.6B | | on a 10,000-row sample, plain English 65 → 79 | build | same |
| 29 Dec | Fast test 4: descriptions by a free model | | usable; +0.5 overall on Mathlib | not built for Mathlib | same |
| 29 Dec | Ranked lookup, trained on a real index | | development 70.0, first set 66.9 | | [ranked-lookup](ranked-lookup/README.md) |
| 29 Dec | Ranked lookup on the second set, unseen | | 68.0 against `--combined` 63.4 (+4.6, 3.0 to 6.3) and LeanExplore 74.2 | | same |
| 29 Dec | Stages | Where are answers lost? | in the 30 for 91%, yet MRR 72; Qwen alone 50.4 on all of Mathlib | ordering, not finding | same |
| 30 Dec | Offline second stages | Recombine saved signals | best +1.4 to +1.7 (trees on benchmark-style queries) | adopt | same |
| 30 Dec | Other cross-encoders | bge-reranker-v2-m3, mxbai-rerank-base-v2, granite r2 | *see phase 7* | | same |

## Phase 1, 4 to 12 December

**Goal:** a tiered lookup (Physlib, then Physlib Alpha, then Mathlib) on a CPU, with a frozen evaluation.

- **Design.** One text per declaration, embedded with bge-small-en-v1.5; exact cosine search; namespace-first ordering;
  exact names answered first. [ADR 0004](../docs/adr/0004-retrieval-models.md) chose the models,
  [ADR 0003](../docs/adr/0003-serving-engines.md) the serving.
- **Frozen evaluation.** [benchmarks/lookup-evaluation-v1.yaml](../benchmarks/lookup-evaluation-v1.yaml), frozen in PR 35:
  tuning queries chose every setting, held-out queries were read once per configuration fixed in advance.
- **Results that shaped the design:**
  - bge-large is no better than bge-small on tuning and costs far more CPU
    ([embedding-model-comparison](../docs/embedding-model-comparison.md)).
  - Routing queries to part of a library always lost answers; the oracle ceiling (0.63) was never approached
    ([hierarchical report](../docs/hierarchical-retrieval-report.md)).
  - The cross-encoder over each library's best 10 raised held out from 0.492 to 0.534; the 8-bit model was worse.
  - City's graph: one relation raised held out from 0.498 to 0.514, nothing on MathlibQR; graph expansion reached
    answers only by adding about 200,000 candidates ([graph report](../docs/graph-retrieval-report.md)).
  - A separate docstring channel raised MathlibQR recall@200 by 6.1 points with no MRR gain
    ([field retrieval](../docs/field-retrieval-evaluation.md)).
  - Generated additive twins crowded rankings (−0.013); they are filtered ([dense prototype](../docs/dense-prototype.md)).
- **Agents.** A Codex subscription benchmark (10 tasks) and the context-engine comparison (17 tasks) did not show token
  savings ([subscription](../docs/subscription-agent-benchmark.md), [context](../docs/context-agent-evaluation.md)).

## Phase 2, 24 to 26 December

**Goal:** what search Frontier's Writer agents should get ([PhyslibFrontier-meta issue 183](https://github.com/physlib-community/PhyslibFrontier-meta/issues/183)).
Each experiment fixed its rule before scoring.

- [frontier-search](frontier-search/README.md): text search with operators spelled out did as well as embeddings
  (−0.046, −0.115 to +0.028); grep found 37 of 42; Loogle 12 of 14 on Mathlib types. Hourglass graph walk:
  +0.048 (+0.0005 to +0.096), barely over its mark.
- [free-agent](free-agent/README.md): Qwen3.5 4B and 9B on 81 tasks, 486 runs. Text search saved tokens and solved about
  five times as many tasks as grep; combined search's saving was not shown for the 9B.
- [exact-hint](exact-hint/README.md): `exact?` closed 23 of the 84 goals search missed, 27% (18 to 38), under the 30% mark.
- [duplicate-check](duplicate-check/README.md): 3 of 11 known duplicates found, 11.7% of merged lemmas flagged; not built.
- [novelty-check](novelty-check/README.md): meaning search passed both marks on 23 tickets.
- [writer-comparison](writer-comparison/README.md): PhysRAG combined with descriptions beat `find_declaration` on both sets,
  +10.0 (6.0 to 13.9) and +27.9 (24.6 to 31.4).

## Phase 3, 26 to 28 December

**Goal:** measure PhysRAG on a public benchmark, [LeanExplore Bench](https://huggingface.co/datasets/project-numina/lean-explore-bench),
developing only on its 640 development queries. Full record: [leanexplore-bench](leanexplore-bench/README.md); research on
the other systems: `runs/reports/Lean search engines compared fairly.md` (local, not committed).

| Round | Change | Score | Against the round's baseline | Decision |
|---|---|---|---|---|
| 1 | Shipped standard / rerank | 36.2 / 45.2 | | |
| 2 | Keyword search fused, 50 reranked | 52.7 | +7.5 (5.3 to 9.7) | passed |
| 3 | LeanSearch v2 descriptions in the reranked text | 65.6 | +12.9 (9.9 to 15.8) | passed |
| 4 | Descriptions by keywords only, no extra vectors, 20 reranked | 64.7 | +1.8 against vectors | shipped as `--combined` |
| 5 | bge-small trained on 50,000 Lean pairs | 66.4 | +1.8 (0.2 to 3.4); mark 3 | not shipped |
| 6 | Cross-encoder trained on made questions | 63.6 | −2.8 (−4.6 to −1.1) | rejected |
| 7 | Rerank 30 | 66.0 | +1.4 (0.3 to 2.6) | shipped (PR 47) |
| 8 | Qwen3-Reranker-4B / 0.6B | 69.9 / 63.8 | +3.8 (1.5 to 6.1) / −2.3 | 4B too slow (6.8 s a result) |
| 9 | Whole statements in results | 66.1 | +0.0 | shipped for agents |
| 10 | LightGBM trees choose and order 30 | 68.6 | +2.6 (0.8 to 4.3); mark 3 | not shipped |
| Test | `--combined`, test split, once | 63.9 / 67.6 graded / 64.4 strict | Octo Search +0.1 | |

The test-split result: Lumen 92.8, Lean Finder 83.9, LeanSearch 74.4, Octo Search 67.7, **PhysRAG 67.6**, LeanExplore 49.0,
BM25 32.1 (all graded).

## Phase 4, 28 December

**Goal:** does PhysRAG save small agents tokens against grep and `find_declaration`? A combined run of 90 jobs on three
models ([free-agent](free-agent/README.md)).

- Partial results on 237 of 267 task-model pairs: searching found more answers than grep; PhysRAG did not reliably save
  tokens; `find` was steadier.
- **Stopped on 28 December by the maintainer** as not useful. The audit that led to it: `find`'s tool description taught
  agents to recover from misses while PhysRAG's did not, so the comparison was of presentations, not search; timed-out
  requests were not counted; small models used grep badly; PhysRAG allowed `per_library` up to 50, and the 4B model asked
  for 50.
- **Decision:** measure token savings by A/B tests on real Writer tasks instead. Not run yet.

## Phase 5, 28 to 29 December

**Goal:** compare with LeanExplore as it is today, on queries neither system was developed on
([fresh-queries](fresh-queries/README.md)).

- A first pilot found faulty name and mid-proof queries; prompts were fixed; a second pilot passed. Neither judge model
  reached the grading marks (best: 73 of 100 good answers accepted, mark 75), so only strict scores are used.
- **The overnight run failed at the freezing step** because of a bug in an untested request (see errors). Restarted.
- **Result** on 1,000 queries: LeanExplore 72.6 (70.2 to 74.9), PhysRAG `--combined` 61.5 (58.9 to 64.1), gap 11.1 (8.6 to
  13.5). By kind, PhysRAG lost most on plain English (45.7 against 61.4).
- The audit of why (from LeanExplore's public code and our numbers): if PhysRAG ordered as well as LeanExplore wherever it
  held the answer it would score 72.9; if it found everything LeanExplore found, 67.7. So ordering mattered more than
  finding.

## Phase 6, 29 December

**Goal:** fast tests of four ideas from the audit, each on existing artifacts or a sample ([close-gap](close-gap/README.md)).

| Test | Result | Decision |
|---|---|---|
| 1+2. Trees with use counts, order-aware statement matching, query-kind signals | new queries 61.0 → 65.0 (+4.0, 2.3 to 5.7); development 66.0 → 68.6 | build |
| 3. Qwen3-Embedding-0.6B as an extra search | on 9,988 rows: 78.5 against 67.4; plain English 65.0 → 79.2 | build |
| 4. Descriptions written by gpt-oss-20b | fill-in +3.1 (−0.2 to 6.7) on 162 queries, about +0.5 overall | not for Mathlib; useful for Physlib |

**Caveat recorded later:** test 3's sample had about a thirtieth of Mathlib's look-alikes, which inflated every model. On
all of Mathlib Qwen alone scores 50.4 on development, not 78.5 (phase 7, stages).

## Phase 7, 29 to 30 December

Full record: [ranked-lookup](ranked-lookup/README.md); design: [ADR 0007](../docs/adr/0007-ranked-lookup.md) (Proposed).

**What was built** (`physrag lookup --ranked DIR`, not the default):
- every index counts how often each name is used (`src/physrag/dense/uses.py`);
- `physrag dense update --large` stores Qwen3-Embedding-0.6B vectors, one text at a time because the 8-bit model's vectors
  depend on the batch;
- `src/physrag/lookup/ranker.py`: candidates from bge-small, keywords, their fusion and Qwen; first trees choose 30; the
  cross-encoder scores them; second trees order them.

**7.1 Training and first scores** (run 52556828562): development 66.1 → 70.0 (+3.9, 1.9 to 6.0); first set 61.5 → 66.9
(+5.3, 3.6 to 7.1). Both sets had been seen.

**7.2 The second set, unseen** (runs 52556836392, 52614155101): `--combined` 63.4, ranked 68.0 (+4.6, 3.0 to 6.3),
LeanExplore 74.2. By kind: statement 80.3 against LeanExplore 81.0; plain English 52.1 against 65.3.

**7.3 A retraining run was started and cancelled** (run 52632300664, 22:59 to 23:15 on 29 December): four times the made
questions plus the first set. Cancelled by the maintainer because it was a guess made before diagnosing the loss.

**7.4 Stages** (run 52635057808): the place of each answer at every stage, over 608 development and 995 second-set queries.

| MRR@10, development | bge-small | Qwen | keywords | first trees | cross-encoder | final | answer in the 30 |
|---|---|---|---|---|---|---|---|
| all | 37.7 | 50.4 | 44.0 | 65.7 | 70.9 | 72.4 | 91.1% |
| natural language | 36.7 | 68.9 | 49.4 | 73.1 | 82.6 | 83.6 | 96.2% |
| names and keywords | 45.4 | 56.5 | 55.0 | 74.0 | 80.6 | 78.3 | 98.6% |
| real questions | 25.3 | 39.3 | 26.5 | 46.5 | 52.0 | 52.4 | 77.9% |
| formal | 43.7 | 36.8 | 45.8 | 69.7 | 68.6 | 75.4 | 92.1% |

Findings: Qwen transfers (it beats bge-small by 34 points on natural language) but the sample overstated it; only 4.3% of
answers are lost choosing the 30; the loss is in ordering the 30; for 12.3% of real questions no search has the answer in
its first 100.

**7.5 Offline second stages** (run 52636602599 saved every candidate's signals and the cross-encoder's scores for the first
100; [offline.py](ranked-lookup/offline.py) tries second stages in minutes, with no model run). 631 development and 995
second-set queries:

| Second stage | Development | Second set |
|---|---|---|
| Shipped trees | 69.9 | 68.0 |
| Cross-encoder alone | 68.4 | 65.9 |
| z(cross-encoder) + 0.6 z(first trees) | 71.1 | 67.7 |
| Rerank 100 instead of 30 | 69.4 | 68.3 |
| Lumen-like trees (63 leaves, feature fraction 0.8) | about 71 | about 67 |
| **Trees trained on benchmark-style queries** (5-fold on development; second set scored by trees trained on development) | **71.3** | **69.3** |

Recombining the same signals gains about 1.5 at most; reranking deeper gains nothing. The cross-encoder is the limit.

**7.6 Other cross-encoders** (run 52646632588): the same 30 candidates scored by granite-embedding-reranker-english-r2
(150M), bge-reranker-v2-m3 (568M) and mxbai-rerank-base-v2 (494M). Alone, granite scored 61.4 and bge-reranker-v2-m3 60.0,
against 68.4 for the shipped gte-reranker-modernbert-base; with trees, 67.1 and 66.2 against 70.4. Both were slower (16.9
and 28.2 s median for 30, in PyTorch). mxbai had not finished when the design was frozen. **The shipped cross-encoder
stays.**

**7.6b CPU cost** (run 52648922069): on a 4-CPU, 16 GB runner, all three libraries: `--combined` 17.7 s median (30.6 at
the 95th percentile), ranked 18.8 s (23.7). Peak memory 5.2 GB with both loaded; index 1.1 GB, models 1.6 GB, trees
0.6 MB. Details in [ranked-lookup](ranked-lookup/README.md#cpu-cost-30-december-2026-run-52648922069-speedpy).

**7.6a First trees on benchmark-style queries** (offline): retraining the trees that choose the 30 as well lowered both
sets (development 68.2, second set 63.1) and dropped answers from the 30 (88% against 91%). **The shipped first trees stay.**

**7.7 The final evaluation.** Plan and criteria fixed before the third set existed: see
[ranked-lookup, "Final evaluation"](ranked-lookup/README.md#final-evaluation-plan-fixed-on-30-december-2026-before-the-third-set-existed).
All three runs used the same frozen trees: `choose.txt` a4ca9045…, `order.txt` 8c0d6b8e…, `ranker.json` c05bc093…
(sha256, printed by each run). LeanExplore's site returned HTTP 530 on every address from before 04:55 to at least 14:33
on 30 December, so its "Ask LeanExplore" jobs on the third and Physlib sets ran into their 3-hour limit (runs
52646757430 and 52655295290) and the evaluations were scored without it (branch `fix/final-without-leanexplore`).

| Run | Queries | `--combined` | ranked | Gain (95%) | S@1 | R@10 | R@50 |
|---|---|---|---|---|---|---|---|
| 52737330527, third Mathlib set | 1,000 | 60.7 | **67.7** | +7.0 (5.3 to 8.6) | 51.2 → 57.9 | 77.1 → 84.6 | 82.2 → 89.4 |
| 52737337655, Physlib set | 932 | 70.9 | **76.6** | +5.6 (4.1 to 7.2) | 63.2 → 68.6 | 84.4 → 90.4 | 88.0 → 94.3 |
| 52748703816, bench test split (second use) | 2,560 | 63.8 | **71.4** | +7.7 (6.7 to 8.7) | 55.7 → 63.7 | 78.0 → 85.3 | 83.4 → 89.9 |

By kind, `--combined` → ranked:
- Third set: statement 67.6 → 83.4, need 66.8 → 73.0, name 62.0 → 64.7, words 46.5 → 49.7.
- Physlib: statement 81.5 → 92.3, need 68.1 → 75.3, name 73.3 → 75.1, words 60.9 → 63.6 (250, 214, 250, 218 queries;
  Physlib has only 319 declarations used in another file, and too few words and need queries passed the check).
- Test split: formal 62.8 → 78.5, names and keywords 79.7 → 83.3, natural language 73.6 → 78.2, real questions 38.9 → 45.7.
  2,470 of 2,560 answers are in the index; `--combined` scored 63.8 here and 63.9 (ungraded) on 28 December.

**Against the criteria fixed beforehand:** 1, the gain's interval lies above zero, met on all three; 2, no material loss
on statements, met (+15.8 Mathlib, +10.8 Physlib); 3, plain English improves, met (+3.2, +2.7), though the gain is small.
4, LeanExplore: not measured. **The 74–75 target is not met on Mathlib** (67.7 unseen, 71.4 test split); Physlib's 76.6 is
a different, smaller library, with no competitor measured on it. The test-split score is strict, while the published
scores beside it were graded, which favours them. The remaining gap is mostly plain English and real questions.


## The other systems, and what PhysRAG took from them

From the systems' papers, public code and live services, read on 28 and 29 December 2026. Parameter counts are of the
models a query runs through.

| System | Candidates | Ordering | Models at query time | Development score (graded) |
|---|---|---|---|---|
| Lumen (LeanExplore's development version; tuned on the development split) | Qwen3-Embedding-8B over name, statement and description (1,000) + BM25 (1,000) | LightGBM, then Qwen3-Reranker-4B on about 135, a second LightGBM, then a paid closed model on 20 | about 11.6B + closed | 92.6 |
| Lean Finder | one fine-tuned 7 to 8B embedder over formal text | none | about 8B | 84.2 |
| LeanSearch | embeddings over AI-written descriptions with the statement | a large reranker on the first 50 | about 11.6B | 73.7 |
| Octo Search | Qwen3-Embedding-8B, 512 dimensions, over informal and formal text | none (reranker off) | about 7.6B | 68.8 |
| LeanExplore, November | BM25 on names + embeddings of descriptions | reciprocal rank fusion, dependents, Qwen3-Reranker-0.6B (mis-prompted until 24 November) | about 1.2B | 50.6 |
| LeanExplore, live, 29 December | as above, plus trees and a hosted decision model | | not published | 85.0 on 20 queries |
| **PhysRAG ranked lookup** | bge-small (33M), Qwen3-Embedding-0.6B (8-bit), BM25 over names, docstrings and descriptions | LightGBM chooses 30; gte-reranker-modernbert-base (149M); LightGBM orders | about 0.8B, CPU only | 70.0 strict |

**What PhysRAG took:** BM25 fused with embeddings (LeanExplore); AI-written descriptions from LeanSearch v2 (Apache-2.0)
in the keyword index and the reranked text; two LightGBM stages around a cross-encoder (Lumen); Qwen3-Embedding-0.6B as an
extra search (LeanExplore uses it alone); use counts (LeanExplore's dependents count). **What it did not:** 4 to 8B models,
a hosted or paid stage, Lean Finder's RL-written training queries, and LeanExplore's own descriptions, which the benchmark's
query writer saw.

**Lessons that held for PhysRAG:** lexical trees plateau without the cross-encoder's score (Lumen's paper; phase 7.5
agrees); realistic training queries matter more than their number (Lean Finder V2; the second trees gained most from
benchmark-style queries); a small reranker can hurt (Octo with Qwen3-Reranker-0.6B; round 8 agrees).

## Negative results

Each was measured and is not worth repeating without a new reason.

- Routing queries to a library part, by vector, prototypes, neighbours or a linear router (phase 1).
- Graph expansion beyond the first hits; physics-word overlay (phase 1).
- bge-large in place of bge-small (phase 1).
- Longer embedded text with City's signatures or graph context (phase 1).
- A separate docstring channel, for MRR (phase 1).
- The 8-bit cross-encoder (phase 1).
- Training the cross-encoder on made questions: −2.8 (round 6).
- Reranking more than 30 with the same model: rounds 7 and 7.5.
- Qwen3-Reranker-0.6B: worse than the shipped cross-encoder (round 8).
- Lumen-like larger trees: no gain over 15 leaves (7.5).
- A fixed per-kind blend: helps development, not the second set (7.5).
- `exact?` as a hint to the Writer (phase 2).
- An automatic duplicate check by `exact?` (phase 2).
- The small-model agent test as run on 28 December (phase 4).
- ONNX Runtime's memory arena and memory patterns off: the ranked lookup's peak falls 168 MB (4%), answers identical, speed unchanged (run 53034385362, [ranked-lookup/README.md](ranked-lookup/README.md)).

## Errors and corrections

- **26 to 28 December, phase 4:** the agent test was designed with unequal tool descriptions and let agents ask for 50 hits
  a library. Found in the audit after partial results; the test was stopped.
- **28 December, phase 5:** a step that asked LeanExplore whether it held each answer was tested only against a stand-in;
  the overnight run failed at it (`Service.get()` got two values for `path`). Fixed with a positional-only argument and a
  live test. Rule since: run every step for real on a few items before leaving a long run alone.
- **29 December, phase 5:** an explanation called the descriptions file "a fixed, older public set, Mathlib only", which
  was unclear; the index itself follows the newest Physlib and Mathlib at Physlib's pin, and only the descriptions file is
  older.
- **29 December, index publishing:** two commits were pushed to PR 50's branch after it was merged and reported as part of
  it. They were redone in PR 51 with ADR 0006.
- **29 December, phase 6:** test 3's sample result (78.5) was treated as a forecast for the full system. On all of Mathlib
  Qwen alone scores 50.4. Projections built on it (for example "74 to 77") were wrong.
- **29 December, phase 7:** ADR 0007 says the default changes only past a mark "set before it is scored". No mark was set
  before the second set was scored, so that result cannot change the default.
- **29 December, phase 7:** a 4B estimate from round 8's saved order was tried on the new pipeline and dropped: the 4B had
  ranked only 61% of the new candidates, so the estimate was meaningless.

## How to reproduce

Everything runs on free GitHub Actions; nothing needs a key or a paid service. Models and data are pinned by revision and
digest in `src/physrag/dense/models.py` and in each workflow.

1. **The index with use counts and Qwen vectors:** `.github/workflows/ranked-train.yml`, jobs `seed` and `index` (about
   72 minutes on 20 runners). Or locally: `physrag dense update --large`.
2. **The trees:** the same workflow's `collect`, `choose`, `rerank` and `order` jobs; artifact `trees`.
3. **Scores on a query set:** `experiments/ranked-lookup/train.py run`, then `experiments/leanexplore-bench/bench.py report`.
4. **Stages and saved candidates:** `.github/workflows/ranked-stages.yml` and `ranked-dump.yml`.
5. **Offline experiments:** `python experiments/ranked-lookup/offline.py <dump> <training> <trees> [name=<scores>]`, on a
   laptop, in minutes.
6. **New query sets:** `.github/workflows/fresh-queries-2.yml` and `fresh-queries-3.yml` with `experiments/fresh-queries/queries.py`.

Artifacts of GitHub runs are kept for 14 to 30 days; the run numbers above identify them.
