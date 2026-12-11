# Mathematical knowledge graph: research report

The maintainer's brief of 10 December 2026, "PhysRAG — Mathematical Knowledge Graph Integration and Retrieval Research", asks how much of the retrieval work now done by a neural model can be done instead by the structure of formal mathematics: the declaration graphs of Mathlib and Physlib that Physlib City exports. The embedding model stays fixed at BAAI/bge-small-en-v1.5 throughout, so any gain comes from structure, not a bigger model.

This is its report, written on 10 December 2026. Other documents give the detail:
- [the join and coverage report](graph-join-report.md) (Phase I);
- [docs/graph.md](graph.md): the graph's format and the opt-in ranking (Phase II);
- [experiments/graph-retrieval](../experiments/graph-retrieval/README.md): every script, log and result file (Phase III and §8).

**Nothing here changes a default.** `physrag lookup`, the MCP server and the HTTP server rank as before. The graph ranking runs only in `physrag quality --graph`.

**The evaluation is frozen:** [benchmarks/lookup-evaluation-v1.yaml](../benchmarks/lookup-evaluation-v1.yaml). Tuning queries chose every setting. The held-out queries were read once, for six configurations fixed beforehand on the tuning evidence, and then once more through the lookup itself for the chosen one.

## Answer to the central question

**Structure helps, within limits.** One relation, the declarations named in a hit's statement, raised held-out MRR@10 from 0.498 to 0.514, and Mathlib's from 0.443 to 0.466. No other model was used. The gain sits entirely in Mathlib concept queries, and it didn't carry over to MathlibQR, an external benchmark, where MRR@10 stayed at 0.323. Overall, the gain is small: Hit@10 rose from 68.3% to 69.1%, against a target of 85%.

**Most of the graph's potential is still unrealised.** Within two hops of the first 10 hits, the graph reaches 119 of the 124 tuning answers that the 200 candidates miss. A walk with a degree cap of 200 reaches 60 of them. A score that brings them into the top 10 without promoting thousands of wrong declarations hasn't been found: the chosen ranking brought 2 of 120 such held-out answers into the top 10.

**Agent expenditure: not demonstrated.** The only measurement is a proxy, the bytes of tool responses a fixed policy reads. It is not tokens, not cost and not an agent. On it, the graph saves little beside PhysRAG itself: 10,196 bytes per success against 10,614. Both read about a fortieth of what a naive grep policy reads.

## Recommendation

| Component | Verdict | Evidence |
| --- | --- | --- |
| City importer, compact graph, `physrag graph build` and `check` | Keep | Builds from the frozen release, and every file is verified before use. The join matches City's own checker exactly |
| Graph ranking: type references out of the first 10 Mathlib hits, weight 0.03 | Keep, opt-in in `physrag quality --graph` only | Held out: MRR@10 +0.016 (95% interval +0.008 to +0.024), 53 improved against 24 worsened. No change on MathlibQR (44 improved, 54 worsened). Warm median 34–40 ms; peak memory +361 MB |
| Incoming, proof and value relations, and both-way walks | Reject | Each lowered tuning MRR@10, or did nothing |
| Module routing (Experiment D) | Reject | Within ±0.005 of the baseline on tuning, with as many worsened as improved |
| Physics-conditioned lifting (Experiment E) | Reject as physics conditioning; equivalent to the overlay | It helped general Mathlib queries as much as physics-flavoured ones, like Step 3's global overlay |
| Grouped context (Experiment F) | Reject at this budget | At 10 declarations, groups held the answer less often than the plain list |
| Personalised PageRank, diffusion | Not tried | Experiment A showed that multi-hop reach comes with thousands of extra candidates, and single-hop ranking already saturates on tuning |
| Making the graph ranking a default | Not yet | It's the maintainer's decision. The gain is modest, and the formal-statement sets lose a little |

## Phase I: the graph and the index

[The join report](graph-join-report.md) has the detail. In brief:
- **The join:** City's frozen release joins **273,151 of 278,391** index rows (98.1%) by exact name, the same count City's own checker gives.
- **Misses:** almost all private declarations, whose kernel names are mangled; demangling them is forbidden.
- **Unindexed names:** 87,738 Mathlib declarations, made by `@[to_additive]`, `@[simps]`, `deriving` and constructors, are graph nodes without index rows.
- **No verified bridge from Physlib to the indexed Mathlib:** Physlib's references lead to the Mathlib it was built against, `fc4f59e577fe`. A same-name map covers 17,611 of its 17,640 nodes, and the experiments use it only as a labelled heuristic.

## Phase II: the compact graph

| | |
| --- | --- |
| Nodes, edges | 695,723 nodes; 21,612,882 merged edges from 31,621,735 references |
| Artifact | 278,481,130 bytes: NumPy arrays in compressed sparse row form, both directions, plus name tables |
| Build | 347 s on a busy laptop, streaming the 12 GB of JSON shards through City's reader. A prototype build peaked at 1.9 GB of memory |
| Load and verify | 1.22 s: every file's SHA-256, the manifest digest, then shapes and ranges; arrays memory-mapped read-only |
| Lookup with the graph | Opens in 2.5 s instead of 0.7 s. Warm median 34–40 ms against 34 ms; 95th percentile 40–59 ms against 67–75 ms, within run-to-run noise; peak memory 1,275 MB against 913 MB |

## Phase III: experiments

### Experiment A: how much can the graph reach?

Of the 932 tuning queries, the lookup's 200 candidates miss the answer of 124, 110 of them Mathlib. Every one of those answers is a graph node. The table counts how many become **reachable**, meaning added to the candidates, from the first k hits, and how many candidates that adds. Reachable is not retrieved.

| Seeds k | Relation | Depth | Reached | Median added |
| ---: | --- | ---: | ---: | ---: |
| 10 | type, out | 1 | 21 | 37 |
| 10 | proof, out | 1 | 16 | 52 |
| 10 | all kinds, out | 1 | 23 | 70 |
| 10 | all kinds, both ways | 1 | 38 | 293 |
| 200 | all kinds, both ways | 1 | 85 | 2,847 |
| 10 | all kinds, both ways, through private and generated nodes, degree ≤ 200 | 2 | 60 | 1,461 |
| 10 | all kinds, both ways, through any node, no cap | 2 | 119 | 221,845 |
| 50 | all kinds, both ways, through any node, no cap | 2 | 123 | 232,918 |
| 10 | Physlib → Mathlib by the same-name heuristic, all kinds | 1 | 17 | 216 |

**What it shows:**
- **The ceiling is high.** Two hops reach almost every missed answer, but only by adding a large part of Mathlib.
- **Direction matters.** Outgoing relations add few candidates; incoming ones add many, because popular declarations have tens of thousands of users.
- **Hidden intermediates reach more.** Passing through private and generated nodes reaches 60 instead of 53 at a degree cap of 200, and 119 instead of 106 without one.

### Experiment B: typed expansion

Each relation was tried alone, from the first 10 hits, with weights from 0.005 to 0.04. The table shows tuning MRR@10 at weight 0.02, against a baseline of 0.4895 overall and 0.4162 for Mathlib.

| Relation | Overall | Mathlib | Mathlib improved / worsened | Candidate recall |
| --- | ---: | ---: | --- | ---: |
| Type, out | 0.5010 | 0.4351 | 47 / 17 | 0.8895 |
| Proof, out | 0.4984 | 0.4300 | 55 / 46 | 0.8841 |
| Value, out | 0.4902 | 0.4241 | 27 / 16 | 0.8788 |
| All kinds, out | 0.4960 | 0.4302 | 62 / 40 | 0.8916 |
| Type, in | 0.4660 | 0.3866 | 16 / 76 | 0.8745 |
| Proof, in | 0.4758 | 0.4035 | 43 / 79 | 0.8723 |
| Type, both ways | 0.4947 | 0.4282 | 45 / 34 | 0.8916 |
| All kinds, both ways | 0.4874 | 0.4202 | 60 / 54 | 0.8927 |

**Settings tried and dropped:**
- **Degree normalisation** (dividing by the square root of both degrees) helped type-out a little overall, 0.5039, but worsened more Mathlib queries (34 against 17).
- **More seeds** (k = 30) changed little.
- **Passing through private and generated nodes** lowered every relation.

**Type, out** is the relation kept: the declarations a hit's statement names, such as the structure a theorem is about.

### Experiment C: graph-based ranking

The chosen score: each seed at rank r adds 1/r to every declaration its statement names. The total is divided by the query's largest, and lifts the declaration by a weight. Weights were compared on the tuning queries:

| Configuration (tuning) | Overall MRR@10 | Mathlib | Physics |
| --- | ---: | ---: | ---: |
| Baseline | 0.4895 | 0.4162 | 0.6125 |
| Graph, all libraries, 0.03 | 0.5042 | 0.4407 | 0.6109 (+24 −36) |
| Graph, Mathlib only, 0.03 | 0.5048 | 0.4407 (+53 −25) | 0.6125 |
| Graph, Mathlib only, 0.04 | 0.5072 | 0.4445 (+59 −34) | 0.6125 |
| Step 3's overlay alone | 0.4989 | 0.4313 (+43 −9) | 0.6125 |
| Graph 0.03 with the overlay | 0.5083 | 0.4471 | 0.6109 |

**Mathlib only:** within Physlib the relation hurt (physics 0.6125 → 0.6109), so the ranking applies to Mathlib only.

**Weight 0.03, not 0.04:** 0.04 gained a little more MRR, but worsened 34 Mathlib queries against 25.

**Graph on Mathlib only, with the overlay,** wasn't in the tuning grid; the tuning grid tried the graph on all libraries with the overlay. It was among the six held-out configurations, so its held-out figure has no exact tuning counterpart.

### Experiment D: hierarchical routing with the graph

Two soft routing signals were tried, with global retrieval kept as the fallback:
- **M:** each module scores the 1/rank weights of the first 10 hits it holds, and each candidate is lifted by its module's share;
- **MG:** the same, from the modules of the declarations those hits name in their statements.

On tuning:
- M and MG stayed within 0.005 of the baseline at every weight, and never above it (M 0.4870–0.4903, MG 0.4864–0.4883, against 0.4895);
- improved and worsened queries were roughly even (M at 0.01: +43 −50);
- added to the graph ranking, MG lowered it (0.5013 → 0.4991 at 0.005).

**Kinds of hierarchy:** the hierarchy tried is source-derived, from modules. API maps and inferred communities weren't tried, because the source-derived version showed no signal to build on. Step 2's routers failed the same way, so the gap between oracle routing and real routing that Step 1 measured remains.

### Experiment E: physics-conditioned retrieval

For a Mathlib query, the lookup's first 10 hits in Physlib and Physlib Alpha were followed along all kinds of reference into the Mathlib Physlib was built against. The same-name heuristic then mapped those declarations onto the indexed Mathlib, and lifted them. This is conditional on the query's own physics hits, unlike Step 3's overlay, which lifts every Mathlib declaration Physlib uses.

| Tuning, by file | Physics-conditioned, 0.04 | Overlay |
| --- | --- | --- |
| `known-answers` (the maintainer's set) | +0.020 (+3 −1) | +0.013 (+2 −0) |
| `mathlib-undergrad` | +0.025 (+18 −7) | +0.024 (+19 −3) |
| `mathlib-overview` | +0.027 (+20 −5) | +0.013 (+17 −5) |
| `mathlib-100`, `mathlib-1000` | 0.000, −0.001 | +0.008, +0.003 |

**Held out, alone:** MRR@10 0.5065 against the overlay's 0.5054.

**Not physics-specific.** The gains came from general undergraduate and overview mathematics, which have no physics context. The signal behaves like a "fundamental Mathlib" prior, not like physics conditioning. Without physics-labelled Mathlib queries, conditional relevance can't be separated from popularity. It also rests on the cross-revision heuristic.

### Experiment F: structured context

The question: at a budget of 10 declarations shown, does a short list plus small graph groups around the first hits hold the answer more often than a plain list? Tuning, 932 queries:

| List of 10 | Answer included | Mean size | Mean files to import |
| --- | ---: | ---: | ---: |
| Plain lookup | 650 (69.7%) | 1,002 bytes | 4.8 |
| Graph-ranked | 662 (71.0%) | 997 bytes | 4.8 |
| First 4, plus definitions the first 3 name | 629 (67.5%) | 906 bytes | 6.0 |
| First 4, plus theorems that name the first 3 | 635 (68.1%) | 1,019 bytes | 4.4 |

**Groups displaced better-ranked hits.** At this budget they held the answer less often, so grouping is rejected at this size. Whether a group makes a formalisation agent's work easier can't be measured by answer inclusion; it needs the §8 harness run with a model.

## Held-out results

The chosen configuration, through `physrag quality --json --graph` on all six files, against the frozen baseline. 894 queries, with a paired bootstrap of 10,000 resamples:

| Queries | n | MRR@10 | 95% interval for the change | Hit@1 | Hit@5 | Hit@10 | Improved / worsened |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| All | 894 | 0.4980 → 0.5135 | +0.0075 to +0.0242 | 367 → 382 | 557 → 569 | 611 → 618 | 53 / 24 |
| Mathlib | 604 | 0.4426 → 0.4655 | +0.0112 to +0.0355 | 218 → 233 | 337 → 349 | 378 → 385 | 53 / 24 |
| Physics | 290 | 0.6133 → 0.6133 | none | 149 | 220 | 233 | 0 / 0 |
| `mathlib-undergrad` | 202 | 0.3583 → 0.3976 | +0.018 to +0.063 | 57 → 67 | 94 → 99 | 106 → 109 | 23 / 5 |
| `mathlib-overview` | 253 | 0.5121 → 0.5391 | +0.006 to +0.048 | 110 → 117 | 157 → 163 | 171 → 175 | 28 / 11 |
| `mathlib-1000` | 103 | 0.4748 → 0.4724 | −0.022 to +0.020 | 39 → 38 | 63 → 64 | 72 → 72 | 1 / 4 |
| `mathlib-100` | 29 | 0.3801 → 0.3580 | −0.063 to +0.005 | 9 → 8 | 13 → 14 | 17 → 17 | 1 / 3 |
| `known-answers` | 28 | 0.5418 → 0.5406 | −0.004 to 0.000 | 12 | 21 → 20 | 23 | 0 / 1 |

**Recovered answers.** Of the 130 held-out answers outside the 200 candidates (120 of them Mathlib), the graph brought 2 into the top 10. The gain is reordering, not recovery.

**The six held-out configurations**, fixed on tuning before this measurement:

| Configuration | Held-out MRR@10 | Mathlib improved / worsened |
| --- | ---: | --- |
| Graph, Mathlib only, 0.03 (chosen) | 0.5137 | 54 / 24 |
| Graph, Mathlib only, 0.02 | 0.5117 | 49 / 14 |
| Physics-conditioned, 0.04 | 0.5065 | 34 / 7 |
| Step 3's overlay | 0.5054 | 41 / 7 |
| Graph 0.03 with physics-conditioned 0.02 | 0.5166 | 63 / 27 |
| Graph 0.03 with the overlay | 0.5185 | 74 / 30 |

These come from the experiment scripts, which compute the ranking outside the lookup from cached query vectors. For the chosen configuration they give 0.5137, against 0.5135 through the lookup itself. Their ranks agree on every query file except `mathlib-overview`, where a few differ. The lookup's figures are the ones above.

**The combinations weren't chosen,** although they scored higher. On tuning, graph with the overlay was 0.5083 against 0.5048 for graph alone, but it carries the overlay's own trust question (T26). Picking it now would mean choosing on held-out numbers.

**Failure modes:**
- **Formal statements:** `mathlib-100` and `mathlib-1000` lose a little (1 improved, 7 worsened between them). Their queries are formal statements rather than concepts; why the lifted declarations displace the answer there wasn't analysed.
- **A reorder only:** the ranking can't help when the answer isn't named by any of the first 10.

## External benchmark: MathlibQR

MathlibQR is LeanSearch v2's benchmark: 200 Mathlib targets, each asked six ways. It was measured once more, with and without the graph ranking, through the lookup service, on the 849 queries whose target is in the index. Nothing was tuned on it. The figures are the Mathlib group's first 10.

| Query style | n | MRR@10 without → with | Hit@10 without → with | Improved / worsened |
| --- | ---: | --- | --- | --- |
| All | 849 | 0.323 → 0.323 | 46.6% → 48.3% | 44 / 54 |
| Lean statement | 178 | 0.330 → 0.326 | 46.6% → 49.4% | 8 / 12 |
| LaTeX statement | 179 | 0.218 → 0.218 | 30.2% → 31.3% | 5 / 5 |
| Natural language | 178 | 0.311 → 0.297 | 47.2% → 49.4% | 10 / 22 |
| Slogan | 176 | 0.280 → 0.281 | 45.5% → 46.6% | 7 / 14 |
| Nickname | 118 | 0.588 → 0.617 | 78.0% → 78.8% | 14 / 1 |
| Special case | 20 | 0.110 → 0.110 | 15.0% → 15.0% | 0 / 0 |

**The held-out gain doesn't carry over.** Overall MRR@10 is unchanged, with more queries worsened than improved.
- **Short concept names** ("nickname") gain, like the concept-style sets of the held-out queries.
- **Natural-language and slogan statements** lose more often than they gain, though Hit@10 rises a little in every style: answers enter the top 10 lower down while others drop from first place.

This is the strongest evidence that the graph ranking isn't a general improvement yet. Comparisons with LeanSearch v2's published scores would be invalid: it uses other models, another Mathlib revision, and all 946 queries.

## Token efficiency (§8)

**Follow-up, 10 December 2026:** the subscription-only real-agent experiment is documented
in [the agent benchmark report](subscription-agent-benchmark.md), with its raw CLI events,
failures and accounting limitations. The results below are the original scripted experiments;
they remain proxies, not agent token measurements. Neither experiment establishes Frontier savings.

**Not measured in the original experiment: agent inference cost.** Paid model calls were ruled out,
so that experiment measured no tokens or cost per success. The subsequent subscription-only run
above records actual CLI token usage, with accounting limitations; no Frontier saving is claimed.

**Built: an executable, architecture-independent harness,** [agent_harness.py](../experiments/graph-retrieval/agent_harness.py).
- **Same for every arm:** the tasks, instructions, success check and accounting.
- **The arms differ only in their tools:**
  - A: grep and file reads over the pinned commits;
  - B: PhysRAG's lookup and reads;
  - C: the lookup with the graph ranking, and reads.
- **A task:** identify the declaration that states a benchmark fact, read its statement, and name its module.
- **Success:** an accepted answer, with the module that declares it.
- **Recorded:** every reply's usage, whatever the provider reports, and every tool call and response size. Failed tasks are counted in every sum.
- **Running it** needs a model adapter, which is the only provider-specific part.
- **Checked with a dry run:** a scripted policy stood in for the model on 30 held-out tasks. It searched once, read the first hit, and answered with it. The run checks that the tools, accounting and success check work end to end; its success counts are not agent results:
  - grep: 0 of 30, 110,687 response bytes;
  - lookup: 14 of 30, 101,011 bytes;
  - lookup with the graph: 13 of 30, 100,104 bytes.

  The grep arm's 0 shows a limit of the scripted policy: it reads only a declaration's short name from the source, without its namespace, so its answers never match a full name. A model would qualify the name; the policy doesn't.

**Measured: a proxy, tool-response bytes.** A fixed, scripted discovery policy ran on every held-out task with an answer in the index, and the proxy counts the bytes its tool responses return. It is not an agent and not tokens, and it says nothing about cost per formalisation.

**The policy.** It makes the arm's search call, then reads 40 lines around each listed declaration of the answer's library, in order, until it reads an accepted answer, at most 5 reads.
- **The lookup arms** show 5 hits per library.
- **The grep arm** searches declaration lines for each of the query's three longest words, at most 100 lines per search, over the library's registered roots at the pinned commit. Tau Ceti is excluded.
- **Success** means an accepted answer was read. Bytes count every response, failed tasks included.

| 894 held-out tasks | Found | Response bytes | Bytes per success | Median bytes per task | Tool calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| A: grep and reads | 51 (5.7%) | 22,492,716 | 441,034 | 24,122 | 6,374 |
| B: PhysRAG lookup and reads | 557 (62.3%) | 5,911,749 | 10,614 | 5,832 | 3,517 |
| C: lookup with the graph, and reads | 569 (63.6%) | 5,801,464 | 10,196 | 5,388 | 3,459 |
| Mathlib only (604): A, B, C | 22, 337, 349 | | 786,299; 12,809; 12,058 | | |
| Physics only (290): A, B, C | 29, 220, 220 | | 179,108; 7,251; 7,242 | | |

**What it shows, and what it doesn't:**
- **The graph:** 12 more successes and 4% fewer bytes per success than PhysRAG alone, all of it in Mathlib. That is the held-out ranking gain seen from a reader's side, not a separate result.
- **Grep:** this policy is deliberately naive, and an agent greps far better, with names, regular expressions and several rounds. So the grep arm's figures say nothing about what an agent would spend, and the factor of 40 between grep and the lookup is not a claimed saving.
- **Inference cost:** response bytes become input tokens only once an agent reads them, and an agent's own reasoning and retries usually cost more. Only the harness, run with a model, can measure cost per success.

## Resource trade-offs

| | Baseline | With the graph |
| --- | --- | --- |
| Extra artifact | none | 278 MB graph, plus 12 GB of JSON once to build it |
| Build | none | 347 s, once per City release |
| Opening the lookup | 0.7 s | 2.5–2.6 s: loading, verifying and joining the graph |
| Warm median, 300 queries | 34 ms | 34–40 ms |
| Warm 95th percentile | 67–75 ms | 40–59 ms |
| Peak memory | 913–914 MB | 1,275 MB |
| Embedding model | bge-small, unchanged | bge-small, unchanged |

Latency was measured on 10 December 2026: two runs of each, alternating, through `LookupService.answer`, on 300 tuning queries after 10 warm-up queries, on an Intel Core Ultra 7 155U laptop, CPU only. The 95th percentiles vary more between runs than between configurations. Both stay far inside the brief's earlier limits of 200 ms and 4 GB. Where the extra 361 MB goes wasn't separated. Loading reads all 278 MB of files to check their SHA-256; the arrays are memory-mapped, and the pages read count toward the working set. The names and the join's tables are Python objects.

## Unresolved compatibility issues

- **Two Mathlibs.** Physlib's dependency edges point at Mathlib `fc4f59e577fe`; the index holds `e97ceade1435`. Experiment E's cross-library signal rests on a same-name heuristic, never verified as identity.
- **Private names.** 4,132 index rows can join only by demangling, which is forbidden.
- **The graph must match the index.** A new daily index needs a City graph at the same revisions, or the ranking refuses it. The frozen release matches only the frozen evaluation index.

## Recommended production changes

**None yet.** To make the graph ranking the lookup's default would need:
1. the maintainer's decision, given a gain of +0.016 MRR@10 and small losses on formal-statement queries;
2. a City graph built for each index revision the lookup serves, with the release's provenance trusted (T27);
3. `physrag lookup`, MCP and HTTP to accept `--graph`, as `quality` does now.

## Future research

- **Scoring the reachable set.** Experiment A's two-hop walks reach most missed answers; the open problem is a score for them. A small learned re-ranker over typed-path features, trained on tuning queries, is the next thing to try.
- **Index the generated declarations,** such as `to_additive` twins and `simps` lemmas, as aliases of their source declarations, rather than embedding them.
- **A graph of Mathlib at Physlib's pinned revision,** so physics-to-Mathlib edges become verified rather than heuristic.
- **Physics-labelled Mathlib queries,** to tell physics conditioning from popularity in Experiment E.
- **Extend the subscription-based §8 run** with complete accounting, a stable adapter and more tasks.

## Reproducing

[experiments/graph-retrieval/README.md](../experiments/graph-retrieval/README.md) lists every script, its inputs, its log and the result file it writes.
