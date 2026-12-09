# Hierarchical retrieval: report

The maintainer's brief of 9 December 2026, "Hierarchical Mixture of Retrieval Experts", asked three things of the lookup's search in words:
- whether routing a query to the right part of Physlib or Mathlib could raise it toward a mean reciprocal rank (MRR@10) of 0.65 and 85% of answers in the top 10;
- whether the Mathlib that Physlib already uses could help;
- whether a declaration dependency graph could help.

This is the report it asks for, written on 9 December 2026. [docs/lookup.md](lookup.md) gives each step in full:
- [Routing by hierarchy](lookup.md#routing-by-hierarchy) (Step 1);
- [Routers tried](lookup.md#routers-tried) (Step 2);
- [Mathlib that Physlib uses](lookup.md#mathlib-that-physlib-uses) (Step 3);
- [Expanding along dependencies](lookup.md#expanding-along-dependencies) (Step 4).

**Nothing here changes a default.** `physrag lookup`, the MCP server and the HTTP server rank as they did before the experiment.

**The evaluation is frozen.** Its rules are [benchmarks/lookup-evaluation-v1.yaml](../benchmarks/lookup-evaluation-v1.yaml). Pull request #30 proposed them on 9 December 2026, after Step 1's ceiling, which read only the tuning queries, and before every other measurement here. The maintainer froze them after the experiment, without changing them, so every figure below was measured under the frozen rules.

## Recommendation

| Component | Verdict | Why |
| --- | --- | --- |
| `physrag quality-oracle`, the routing ceiling (Step 1) | Keep, as a diagnostic | It measures how much knowing an answer's place would gain, and changes no ranking |
| Routing by the query's vector: prototypes, neighbour votes, a linear router (Step 2) | Reject | Each lowered the tuning queries' MRR@10 (best: 0.488 against 0.489) |
| The overlay of Mathlib that Physlib uses (Step 3) | Keep, opt-in, in `physrag quality --overlay` only | The one component with a held-out gain: MRR@10 0.498 → 0.505, 41 wins against 7 losses, 11 MB of memory |
| Graph expansion along City's references (Step 4) | Reject | Within Physlib it lowered MRR@10 at every setting. Into Mathlib it added nothing clear beside the overlay (29 wins, 22 losses at best) |
| A low-rank metric for each branch | Defer | The brief tries it only once routing works, and routing did not work |
| Personalised PageRank | Defer | The brief tries it only if simple expansion leaves headroom, and it left none |
| Edges inside Mathlib, from City's export with Mathlib as a root | Defer: the maintainer's decision | Most misses are in Mathlib, and no compatible graph has such edges |
| MathlibQR, an external benchmark | Measured once; see [External benchmarks](#external-benchmarks) | 179 of its 200 targets are in the index. With one top 10: Hit@10 45.9%, MRR@10 0.319. The overlay: 24 wins, 12 losses |

**Not ready for the lookup's default.** The overlay should not become a default yet. Two things stand in the way:
- the gain is small: 0.007 of MRR@10 overall, 0.011 on Mathlib;
- the overlay rests on City's build outputs, which GitHub keeps for 14 days, and on the maintainer trusting them ([threat model](threat-model.md) T26).

## The evaluation

**The index.** 278,391 declarations:
- 27,847 from Physlib's repository at `22985cd1281c`: its roots Physlib, PhyslibAlpha and QuantumInfo;
- 250,544 from Mathlib at `e97ceade1435`.

They are embedded with bge-small-en-v1.5 (384 dimensions).

**The queries.** 1,826 queries, from [benchmarks/known-answers.yaml](../benchmarks/known-answers.yaml) and the five files of [benchmarks/query-sets](../benchmarks/query-sets).
- **The split:** a query is held out if the first byte of the SHA-256 of its identifier is odd. That gives 932 tuning queries and 894 held out.
- **Tuning queries** chose every setting.
- **Held-out queries** measured the overlay once, after its setting was pushed in commit `b5ab3a8`. This report adds measures of the unchanged lookup on them: candidate recall, and one top 10 for all libraries.

**The brief's baseline.** It records 866 held-out queries, MRR@10 0.497 and Hit@10 67.9%. That is the five query-set files without `known-answers.yaml`: measured again here, 0.4966 and 67.9%. With the 28 held-out known answers added, the baseline is 894 queries, MRR@10 0.498 and Hit@10 68.3%. This report uses the 894.

**API-map queries against the indexed text.** The 606 queries of `physlib-api-maps.yaml` are sentences from Physlib's `API-map.md` files. Their answers are the declarations those sentences list. The check compared each query with its answers' indexed text: name, module, docstring and statement. Words are runs of lower-case letters and digits, leaving out 19 common English words such as "the" and "of".
- **Verbatim:** no query appears verbatim in an answer's indexed text.
- **Every word:** 16 queries have every word in one answer's text: 11 of the 327 tuning queries and 5 of the 279 held out.
- **Typical overlap:** the median query has 37% of its words in its best-matching answer's text (tuning) and 40% (held out).

## Results

| Configuration | Measured on | Result | Verdict |
| --- | --- | --- | --- |
| A: the lookup as it is | 894 held out | MRR@10 0.498, Hit@10 68.3%; 85.5% of answers among the 200 candidates | Baseline |
| Oracle routing | 932 tuning | Perfect routing to the answer's framework: MRR@10 0.625, Hit@10 83.7%. To its namespace: 0.642 and 85.0%. The lookup: 0.489 and 69.7% | A ceiling, not a score |
| B: routing by the query's vector | 932 tuning | Best: MRR@10 0.488 against 0.489. The answer's framework was among the router's first 10 for 69.3–84.9% of queries | Rejected; held out not measured |
| C: the overlay | 894 held out | MRR@10 0.498 → 0.505, Hit@10 68.3% → 69.2%, 41 wins and 7 losses | Kept, opt-in |
| D: graph expansion | 932 tuning | Mathlib answers among the candidates: 474 → at most 481 of 584. Beside the overlay, MRR@10 on Mathlib 0.431 → at most 0.436 | Rejected; held out not measured |
| E: the components kept | | C alone, since B and D were rejected | As C |

**Configuration E against A, on the 894 held-out queries.** Each library gets its own top 10, as the lookup answers.

| Measure | A | E |
| --- | ---: | ---: |
| Hit@1 | 41.1% | 41.8% |
| Hit@5 | 62.3% | 63.5% |
| Hit@10 | 68.3% | 69.2% |
| MRR@10 | 0.498 | 0.505 |
| MRR@10, the 604 Mathlib queries | 0.443 | 0.454 |
| MRR@10, the 290 Physlib and Physlib Alpha queries | 0.613 | 0.613 |
| Answers among the 200 candidates (candidate recall) | 764 (85.5%) | 764 (85.5%) |
| Wins / losses against A | | 41 / 7 |

The overlay only reorders the 200 candidates, so it cannot change candidate recall.

**Candidate recall by depth** for A on the held-out queries:

| | Count | Top 20 | Top 50 | Top 100 | Top 200 |
| --- | ---: | ---: | ---: | ---: | ---: |
| All | 894 | 660 | 712 | 738 | 764 |
| Mathlib | 604 | 408 | 446 | 466 | 484 |
| Physlib and Physlib Alpha | 290 | 252 | 266 | 272 | 280 |

**One top 10 for all libraries,** the budget the brief sets for comparisons with other search engines. A on the held-out queries:
- Hit@1 39.3%, Hit@5 59.4%, Hit@10 65.5%;
- MRR@10 0.476.

E was not measured this way.

**Against the brief's targets:**

| Target | Result | Met |
| --- | --- | --- |
| MRR@10 at least 0.65 | 0.505 | No |
| Hit@10 at least 85% | 69.2% | No |
| Warm p95 at most 200 ms | 38–57 ms over four runs, through the lookup service; median 31 ms, with or without the overlay | Yes |
| Serving memory at most 4 GB | Peak 913 MB; 924 MB with the overlay | Yes |

**Artifacts:**
- the index: 545.7 MB on disk, 427.6 MB of it vectors;
- the overlay: 2.0 MB, built in 7 seconds.

The laptop is the one of [Measurements](lookup.md#measurements): an Intel Core Ultra 7 155U with 31.5 GB of memory, CPU only.

## Where the lookup fails

These are the held-out queries unless a line says otherwise.
- **Most answers missing from the candidates are in Mathlib.** Of the 130 answers that are not among the 200 candidates, 120 are Mathlib's. On the tuning queries it is 110 of 124.
- **Many answers are near but not high enough.** 153 answers are among the candidates but below the top 10.
- **The routers were right where the lookup already did well (tuning queries).** Neighbour votes put the right framework first for 399 queries, where the lookup's MRR@10 was already 0.600. On the other 533 queries, where it was 0.407, they chose wrongly.
- **Physlib's use of Mathlib helps only the Mathlib Physlib uses.** The 208 Mathlib queries whose answer Physlib refers to rose from 0.410 to 0.445. The 396 others went from 0.460 to 0.458.
- **The only compatible graph has no edges inside Mathlib.** So it cannot walk from a Mathlib hit to the missing Mathlib answer.
- **Even perfect routing does not rank within a branch (tuning queries).** Searching only the answer's own file, a median of 34 declarations, still leaves 67 of the 932 answers out of the top 10.

## External benchmarks

- **MathlibQR** comes from LeanSearch v2, [frenzymath/LeanSearch-v2](https://github.com/frenzymath/LeanSearch-v2) (Apache-2.0).
  - **What it holds:** `benchmark/MathlibQR.json`, 115,281 bytes, last changed in commit `94f4888cbaf9` on 18 May 2026. It has 946 queries for 200 Mathlib declarations, in up to six styles.
  - **Its corpus:** Mathlib v4.28.0-rc1.
  - **Measured once,** on 9 December 2026, with the maintainer's approval to download it. Its blob hash matched GitHub's. No setting was chosen from it. Its companion list of 171 declarations, `MathlibQR_shared171.json`, was not downloaded.

**Missing targets.** 179 of the 200 declarations are Mathlib rows of the index under the same full name, so 849 of the 946 queries can be answered. Of the 21 missing:
- **10 have names of the form Lean gives an instance written without a name,** such as `instAlgebraCliffordAlgebra`. The index leaves out declarations without a written name (`src/physrag/dense/records.py`).
- **11 have a written name that the index does not hold** at Mathlib `e97ceade1435`, though the index holds their files. For example, the index holds `Group.IsSolvable` in the same file, where MathlibQR names `IsSolvable`. The join is by exact name, so none was substituted, and the rest were not traced.

None of the 946 queries is a declaration's full name, so the lookup's exact-name path plays no part.

**Results.** "One top 10" ranks all 278,391 rows together, the brief's budget for external comparison. "Mathlib's top 10" is how the lookup answers, with each library's hits apart.

| On MathlibQR | Queries | Hit@1 | Hit@5 | Hit@10 | MRR@10 | Among the 200 candidates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One top 10, missing targets counted as misses | 946 | 22.6% | 36.4% | 41.2% | 0.286 | 56.4% |
| One top 10 | 849 | 25.2% | 40.5% | 45.9% | 0.319 | 62.9% |
| Mathlib's top 10 (A) | 849 | 25.6% | 41.3% | 46.6% | 0.323 | 63.1% |
| Mathlib's top 10 with the overlay (E) | 849 | 25.8% | 41.9% | 47.5% | 0.326 | 63.1% |

The overlay lifts 32 of the 179 targets. Against A it wins 24 queries and loses 12.

By query style, with one top 10, on the 849:

| Style | Queries | Hit@10 | MRR@10 |
| --- | ---: | ---: | ---: |
| Nickname | 118 | 78.0% | 0.587 |
| Lean-flavoured | 178 | 46.6% | 0.330 |
| Plain English | 178 | 46.1% | 0.306 |
| Slogan | 176 | 43.2% | 0.267 |
| LaTeX | 179 | 30.2% | 0.218 |
| Special case | 20 | 15.0% | 0.110 |

What it shows:
- **The lookup does worse here than on its own evaluation.** Mathlib's top 10 gives an MRR@10 of 0.323 here, against 0.443 for the evaluation's 604 held-out Mathlib queries.
- **Short names are found; descriptions are not.** A target's common name, such as "Galois connection", finds it in the top 10 78% of the time. Its LaTeX statement does 30% of the time, and a special case of it 15%.
- **"Hard" targets scored higher than "easy" ones:** an MRR@10 of 0.355 against 0.286. That was not looked into.
- **No comparison with LeanSearch v2's published scores.** Those come from other models and another Mathlib revision. This index also misses 21 targets, so the scores are not comparable.
- **LeanExplore Bench:** no public query set was found.
  - **What LeanExplore is:** a search engine for Lean declarations, [lean-explore/lean-explore](https://github.com/lean-explore/lean-explore) (Apache-2.0).
  - **Its repository:** it holds no retrieval queries; its only benchmark files test its parser.
  - So there is nothing to evaluate.

## Rolling back

Nothing the lookup serves changed:
- **The oracle** is a separate command.
- **The overlay** is read only by `physrag quality --overlay`. Leaving the option out ranks exactly as before.
- **The routers and graph expansion** are not built into PhysRAG. Only the experiment's scripts, in [experiments/hierarchical-retrieval](../experiments/hierarchical-retrieval/README.md), try them.

All of it came in through pull requests #29 and #31 to #34, and reverting their merge commits removes it.

## Reproducing

```bash
uv run physrag quality-oracle --index runs/lookup --queries benchmarks/known-answers.yaml \
  --queries benchmarks/query-sets/physlib-api-maps.yaml
uv run physrag overlay --native runs/native-full-evidence --out runs/overlay.json
uv run physrag quality --index runs/lookup --overlay runs/overlay.json
```

**Commands for the other figures.**
- `quality-oracle` and `quality` take `--queries` once for each of the six query files.
- The routers, the graph expansion, the held-out candidate recall, the API-map check and MathlibQR were measured with the scripts in [experiments/hierarchical-retrieval](../experiments/hierarchical-retrieval/README.md). Its README lists each script, the inputs it needs and the log it wrote.

## Not done

- **Searching the Mathlib that a query's physics framework uses,** the brief's first route for mathematics asked in a physics context. No query set says which framework a query comes from.
- **A fresh test set beyond the held-out half.** No one but the maintainer can write or check answers.
- **The overlay with `--rerank`.**
- **Type and value edges tried apart in graph expansion.**
