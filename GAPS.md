# GAPS: PhysRAG V2 context engine

Handover for the brief "PhysRAG V2 — Production Context Engine" (11 December 2026). It lists what is done, what was measured, and what is left, in order. Everything here is experimental: production defaults are unchanged.

## Done and checked

- **Evidence packets: `physrag context`** (`src/physrag/lookup/context.py`, CLI in `src/physrag/api/cli.py`):
  - one JSON packet per exact name, holding the complete elaborated signature, module, `import` line, docstring, source commit and path;
  - with `--graph`, the declarations the statement names, most specific first;
  - byte budget: 4,000 by default, 64,000 at most. Over budget, prerequisites are dropped first, then the docstring is cut at a paragraph. A signature is never shortened.
  - Tests: `tests/unit/test_context.py`. Threat model: T28.
  - **Over MCP, 11 December 2026:** `physrag mcp --context` adds `context` and `lookup_context` (`src/physrag/mcp/context.py`). `lookup_context` returns hits, re-ranked when the server runs with `--rerank`, with their evidence under one shared budget, built by `assemble()`. Evidence digests are checked when the files are opened. Without `--context` the tools are unchanged; HTTP is unchanged. Tests: `tests/unit/test_mcp_context.py`.
- **The V2 index** (`experiments/context-engine/build_index.py`), built from City's records:
  - 358,711 rows, against V1's 278,391; digest `sha256:d0ccf27e…`;
  - the same roots, the same Tau Ceti exclusion and the same model (bge-small-en-v1.5);
  - `evidence.bin` is written beside it, for packets.
- **Measured on the tuning queries:** V1 against V2, representations A, B and C, packet size and speed, and lookup latency and memory. Results are in [docs/context-engine.md](docs/context-engine.md).

## Current results (tuning queries only)

**V1 against V2:**
- **V2 ranks slightly worse:** MRR@10 0.4794 against 0.4895, Hit@10 69.2% against 69.7%. Its 85,916 extra rows, mostly generated twins, cost −0.013.
- **V1's 5,596 rows that City doesn't confirm** cost about 0.003.

**Representations:**
- **B against A:** −0.013 (95% interval −0.051 to +0.023).
- **C against B:** −0.029 (−0.068 to +0.008).
- **Neither helps bge-small.**

**Packets:** median 1,589 bytes, against 3,161 for an 80-line read and 14,064 for the whole file. 0.14 ms each.

**V2 lookup:** p50 36 ms, p95 40 ms, peak memory 1,083 MB; the index is 845 MB on disk.

## Unsuccessful approaches

- **Authoritative coverage as a ranking lever:** more rows, more twins, lower MRR.
- **Richer text (B) and graph context (C)** for bge-small.
- **BM25 over name words as a candidate channel:** recovers 8 to 18 of 124 candidate losses.
- **Re-ranking the best 50 instead of 10:** +13 Hit@10 answers on 300 queries, no clear MRR gain, about 10 s a query on CPU.
- **Parent promotion** (a parent placed above its best child): MRR@10 −0.08 to −0.09.
- **Combining field vectors by rank fusion or mean:** −0.075 and −0.065 within pools. The max over fields and control is inconclusive-positive, not rejected.
- **Batching the embedder (32 texts a batch):** no faster than batch 1 on this 14-thread laptop, about 14 texts a second.

## Known limitations

- **No held-out measurement of V2.** The held-out queries were already inspected in earlier work, so they would be continuity only, not untouched evidence.
- **Representation A vectors on new text:** V2 holds V1's vectors for names V1 holds, so it isn't a pure B index.
- **`BinaryTree` (one tuning answer) is missing from V2,** cause not traced. The first build also dropped named instances; fixed.
- **Prerequisites for Physlib declarations** come only from Physlib's own revision. Physlib's references into Mathlib point at Mathlib `fc4f59e`, not the indexed `e97ceade`, so they're left out. A same-name map exists (`same_name_map`), but it's a labelled heuristic and isn't used.
- **Packets aren't in HTTP** (`physrag serve`) or in plain `physrag lookup` output. A twin's text is near-identical to its original's; neither is merged.

## Unrun

- **Priority 4, adaptive retrieval:** not started.
- **The subscription agent comparison of packets:** not run. Codex instructions are below. No paid or Claude inference was used.
- **MathlibQR on V2:** the coverage gain should show there; 10 of its 21 missing targets were instances.
- **A full B rebuild:** not justified by the bounded test.

## Roadmap (engineering review, 11 December 2026)

From [docs/production-rag-audit.md](docs/production-rag-audit.md); project skills are in `.claude/skills/`. Diagnostics come first: each says *why* the pipeline loses answers before any new architecture.

**Where V1 loses its 932 tuning queries:**
- 124 answers (13.3%) aren't among the best 200 candidates;
- 158 (17.0%) are among them, but not in the top 10.

bge-small is **not** shown to be exhausted. Only concatenated text was tried; independent channels and representations were not.

**Diagnostics 1 and 2: run 11 December 2026** (`experiments/context-engine/diagnostics.log`, V1, tuning):

- **Candidate losses are concept queries.** `mathlib-undergrad` has 56 of the 124 and `mathlib-overview` 38. Formal-statement and API-map queries lose little at this stage: 3, 9 and 14 in `mathlib-100`, `mathlib-1000` and `physlib-api-maps`.
- **The query-form rules** marked 99 queries formal, 833 prose and none as names.
- **BM25 over name words is a weak channel.** Alone, it finds 548 answers in its best 200, against 808 for dense. Added to the dense 200, it recovers 8 of the 124 candidate losses at its best 50, and 18 at its best 200. **Refuted as a main lever:** a name channel without query-to-name vocabulary mapping adds little recall. Concept queries' words aren't in the answers' names.
- **Implication:** the 158 ordering losses (in the 200, not the top 10) are the larger and cheaper target. Re-ranking deeper (item 6) moves up; separate representations (item 4) and parent-child retrieval (item 8) are what could reach concept-query candidate losses.

**Item 6, re-ranking depth: run 11 December 2026** (`experiments/context-engine/rerank_depth.log`). 300 tuning queries chosen by hash, V1, gte-reranker-modernbert-base at full precision:

| Order | MRR@10 | Hit@1 | Hit@10 |
| --- | ---: | ---: | ---: |
| Lookup alone | 0.4917 | 116 | 209 |
| Best 10 re-ranked (today's `--rerank`) | 0.5587 | 142 | 209 |
| Best 50 re-ranked | 0.5640 | 140 | 222 |

- **Re-ranking the best 10 is confirmed on tuning:** +0.067 (95% interval +0.032 to +0.101), with 73 queries improved and 35 worsened.
- **Going to 50 adds 13 answers to the top 10** (+4.3 points of Hit@10), but no clear MRR gain over 10: +0.005 (−0.020 to +0.032), with 25 improved and 38 worsened.
- **The cost:** scoring 50 takes a median 10.0 s per query (16.3 s at the 95th percentile) on this laptop's CPU, so about 2 s for 10. Both are far over the 200 ms p95 target.
- **Implication:** the cross-encoder is the strongest lever measured, but on CPU it suits a batch or agent-side "re-rank on request" mode, not interactive lookup. A smaller or distilled cross-encoder, or re-ranking only concept queries, is the next question. Making `--rerank` the default would also need the held-out check and a latency decision from the maintainer.

**Priority 1, independent field vectors: run 11 December 2026** (`experiments/context-engine/fields.log`):
- **Setup:** 200 answerable tuning queries chosen by hash. Each query's pool is V2's best 50 rows. Each pool row gets three bge-small vectors, embedded separately: name (kind, name and name words), signature, and docstring where one exists. The index vector is the control. Truncation at 512 tokens: 0 names, 25 of 8,415 signatures, 1 of 5,422 docstrings.
- **This measures ordering within pools, not recall.**

| Scoring | MRR@10 | Hit@10 | Change against control (95% interval) | Improved / worsened |
| --- | ---: | ---: | --- | --- |
| Control (index vector) | 0.424 | 130 | | |
| Name alone | 0.247 | 84 | −0.177 | 25 / 87 |
| Signature alone | 0.203 | 77 | −0.221 | 20 / 100 |
| Docstring alone | 0.402 | 122 | −0.022 (−0.068 to +0.027) | 35 / 48 |
| Max over the three fields | 0.444 | 130 | +0.020 (−0.030 to +0.068) | 44 / 43 |
| **Max over the fields and the control** | **0.461** | 134 | **+0.037 (−0.010 to +0.083)** | 39 / 39 |
| Reciprocal rank fusion | 0.349 | 122 | −0.075 | 40 / 60 |
| Mean of scores | 0.359 | 117 | −0.065 | 32 / 58 |

- **Inconclusive, leaning positive:** the max over fields and control is the only combination above the control, and its interval crosses zero. Fusion and averaging hurt.
- **The gain is on formal-statement files** (`mathlib-100` 0.49 → 0.71 on 11 queries; `mathlib-1000` 0.55 → 0.64 on 16), driven by the docstring vector. Concept files barely move: `mathlib-undergrad` 0.15 → 0.16.
- **Not answered:** whether field vectors recover answers outside the 200 candidates. That needs field vectors for a whole library, or a consistently chosen subset of one.
- **No full re-embed was justified.** A docstring-only vector for every row that has one, about two thirds of V2, would take about 4 hours on this laptop. It is the next step if the maintainer wants the recall question answered.

**Priority 3, parent-child retrieval: run 11 December 2026** (`experiments/context-engine/parents.log`, V1, all 932 tuning queries, no new embeddings). A declaration's parent is the declaration its name's longest dotted prefix names, for example `Finset.sum_le_sum` → `Finset`. Identities are kept; nothing is merged.
- **Concept queries often ask for parents:** 113 of 235 `mathlib-overview` answers and 65 of 190 `mathlib-undergrad` answers are declarations with children in the index.
- **Low recovery ceiling:** of the 124 candidate losses, 34 answers are parents. Only 23 are the parent of a row in the best 200, and 14 of a row in the best 20.
- **Promotion hurts. Refuted in this form:** placing a parent just above its best child, when at least 2 (or 3) of its children are in the best 20, gains Hit@10 650 → 656 (658). But MRR@10 falls 0.490 → 0.395 (0.405), with 24 improved against 339 worsened. Inserted parents push correct answers down.
- **Open:** whether *returning* a parent's context next to a child hit helps an agent. That's a context question, for the agent comparison, not a ranking one. A ranking variant would need parents competing on their own score, not inserted.

**Further diagnostics.** Tuning only, existing harnesses, no new dependencies:

1. **A loss table by query form.** Split candidate and ordering losses by query file and by form (a name, a formal statement, prose). Tells which channel to add.
2. **Name channel recall.** BM25 over name parts (NumPy, about 360,000 rows): its recall@200 alone, then the union with dense. This differs from the rejected test, which fused ranks on 42 queries.
3. **Type-head reachability.** For formal-statement misses, how often the answer's signature shares the query's head constants: Loogle-like symbolic search, computed from City's signatures.
4. **Separate representations.** Name words, docstring and signature, each a separate vector, max-pooled per row, in the bounded pool harness (`representation_c.py`). This differs from B and C, which concatenated them.
5. **Twins.** `to_additive` twins are distinct declarations; never merge or alias them. Measure how often the V2 loss is a twin outranking the asked-for one, and whether the query's wording (sum or product, add or mul) separates them.

**Experiments, only if a diagnostic shows room:**

6. **Re-ranking the best 50** instead of the best 10, the strongest measured lever (held out +0.042 at the best 10). Measure Hit@10 and p95 latency.
7. **Union candidates** from dense and BM25, fused by reciprocal rank, then re-ranked.
8. **Parent-child retrieval** for concept queries: a structure's members vote for the structure (LlamaIndex auto-merging).

**Context and agent spending:**

9. **Packets in MCP:** `context`, and packets on the best 5 hits, with a threat model update.
10. **Agent comparison:** grep, lookup, and lookup with packets, subscription-only and with the maintainer's approval, on frozen tasks with conventional tools in every arm.

**Not to repeat without a new hypothesis:**
- embedding routers by hierarchy;
- graph expansion beyond the best hits;
- concatenated contextual text;
- BM25 rank fusion with dictionaries written from tuning misses.

## Historical agent brief (superseded by the final evaluation below)

At the time of this earlier brief, the harness was on the maintainer's local, unpushed branch `codex/subscription-agent-benchmark` (commit `5cdf629`). Its method and first results are in that branch's `docs/subscription-agent-benchmark.md`. That pilot has now been merged into the experimental follow-up branch and preserved unchanged. The instructions below record the earlier three-arm proposal; the final four-arm protocol and results below supersede it.

1. **Arms, in `experiments/graph-retrieval/agent_harness.py`, `arm_tools`.** Every arm keeps `grep` and `read` unchanged: 80 lines, 100 matches.
   - **A:** `grep`, `read`.
   - **B:** plus `lookup`, ordinary PhysRAG.
   - **C:** plus `lookup_context`, the same arguments as `lookup` plus `budget` (default 4,000). Back it with `physrag.lookup.context.assemble` over the hits of a `LookupService` started with `rerank=True`, exactly as `src/physrag/mcp/context.py` does.
   - **One index for B and C:** the V2 index (`runs/v2-index`, `sha256:d0ccf27e…`), because only it holds evidence. Record its digest in a new config.
   - **C's description says** the evidence holds the complete statement and the import, so no read is needed to check it. Don't change the shared task instructions.
2. **A new experiment ID:** `subscription-agent-v2.json`, with the same model, effort, limits, task quotas and seed rule. Choose new tasks by the same rule with a new seed, and never reuse or overwrite the v1 results.
3. **Run gates are unchanged:** subscription authentication only, no API key, stop on exhausted allowance or possible overflow billing.
   - Run `--phase smoke` (one task per arm), then `--phase remaining`, then `audit_subscription.py`.
   - Report the reported token totals, tool calls, response bytes, accepted discoveries and explicit reads, with failed attempts included.
4. **Before claiming savings:** at least 30 tasks per arm. Report tokens per accepted discovery with an interval, and claim no Frontier saving.

## Artifact locations

Not in Git: the repository forbids committing indexes.

| Artifact | Where | Rebuild |
| --- | --- | --- |
| V1 frozen index | `runs/eval-index` (this checkout, ignored) | the frozen evaluation pins its digest `sha256:779ff9e4…` |
| V2 index | `runs/v2-index` | `python -I experiments/context-engine/build_index.py <bundle.json> runs/eval-index <models dir> runs/v2-index` |
| City frozen v1 release | the maintainer's extracted copy (about 12 GB) | download the `city-frozen-v1-…` release and check `SHA256SUMS` |
| Graph | `runs/graph-prod` | `physrag graph build` (docs/graph.md) |
| Query vectors | `runs/vectors/{tuning,heldout}-vectors.npy` | `experiments/hierarchical-retrieval` encodes them |


## Final retrieval diagnostics — completed 11 December 2026

Experimental branch: `codex/final-retrieval-evaluation`, based on main
`383129959837db605d6725a9c94c6d18b073cb7b`, with the previous subscription pilot merged
and preserved. The new sampling rules remain **proposed**, not a change to frozen
fixtures or release gates. No production retrieval defaults, index, graph, registry,
serving architecture or dependencies were changed.

- **Context correctness completed:** the entire successful MCP JSON text, including
  hits, query, provenance and byte count, fits the shared budget. Required signatures
  are complete or explicitly unfit; impossible metadata budgets fail explicitly.
  MCP evidence checksums are mandatory. `--context-graph` supplies revision-checked
  prerequisites independently of ranking. The legacy single-packet CLI preserves
  oversized required signatures and now marks `budget_exceeded`. Regression tests
  cover Unicode, checksums, missing evidence, incompatible graphs and full signatures.
- **Subscription agent completed within the stopping policy:** 17 complete A/B/C/D
  blocks, plus two unmatched failures, using `gpt-6.2-sol` / medium / summary none.
  Accepted discoveries: 13/11/12/13. C's total tokens per accepted discovery are
  53,365 versus A's 53,855, with an interval spanning substantial gain and loss.
  No token-saving claim is established. All 70 main attempts have actual final token
  telemetry. Twelve invalid setup attempts are preserved separately and included in
  whole-execution expenditure; one interrupted setup attempt makes that total a
  lower bound. Expansion stopped at the predeclared 30% allowance reserve (70%
  primary / 22% secondary used), not at 30 completed tasks. Claude Code is installed
  but its fresh read-only probe is unauthenticated; no Claude inference was attempted.
  See [context-agent-evaluation](docs/context-agent-evaluation.md).
- **Independent docstrings completed on the full eligible corpus:** 111,723 docstring
  vectors alongside all 358,711 combined rows; 932 tuning and 946 MathlibQR variants.
  Balanced union tuning MRR: 0.4815 versus 0.4794, inconclusive. External candidate
  recall@200 rises from 59.1% to 65.2% (paired target-cluster interval +4.05 to +8.46
  percentage points), while MRR change remains inconclusive. Candidate recovery and
  final ranking are different outcomes. All 24 fixed 200-candidate cross-encoder
  controls completed; their MRR change is also inconclusive. No additional field,
  mean-pooling or generic fusion loop was started. See
  [field-retrieval-evaluation](docs/field-retrieval-evaluation.md).
- **Stronger free CPU control completed:** BGE-large versus BGE-small on identical
  2,346 source/kind-selected rows and texts, checked input conventions and exact
  NumPy search. Covered tuning MRR falls from 0.7528 to 0.7009; large-model indexing
  takes 2,084 seconds versus 177 seconds for a fresh small-model control. The subset
  covers 94 tuning queries, mostly physics, and 69 external variants, but **no**
  Mathlib-100/1000 targets. It is not a full-library comparison or proof that stronger
  encoders cannot help. The sealed positive-gain trigger was not met, so quantization
  was not run. Qwen3, BGE-base and a Jina code encoder were investigated, not measured.
  See [embedding-model-comparison](docs/embedding-model-comparison.md).

### Recommended operating choices and remaining gaps

Keep basic lookup and BGE-small defaults. Opt-in complete evidence is useful to agents
for fewer explicit source inspections; it has not demonstrated expenditure savings.
Use cross-encoding only when its measured accuracy benefit justifies CPU latency.
The independent channel supplies complementary external candidates, but default
ranking adoption needs fresh validation and a bounded way to rank recovered candidates.
Do not add more representation channels simply to continue tuning.

The evidence does not identify small-model capacity as the principal bottleneck.
The stronger-model control lacks formal-theorem coverage, and the current queries
have been inspected previously. Remaining work is a fresh independent evaluation,
a larger paired agent study (at least 30 before a savings claim), and an outcome-blind
stronger-model corpus with adequate theorem-target coverage. Any further subscription
inference needs a separately identified continuation and available ordinary allowance;
never enable payment or overflow credits to finish a sample.

Retain local exact NumPy search at this scale. These quality experiments do not justify
new server infrastructure or a hosted vector database. No Frontier token, currency,
architecture or proof-discovery benefit follows from this isolated experiment.

Raw observations, sealed configurations, reproduction commands, resource/validation
records and limitations are in [experiments/final-retrieval](experiments/final-retrieval/README.md).
Weights and generated arrays remain ignored under `runs/`; the existing frozen assets
are reused from `C:/Users/rithw/source/repos/PhysRAG/runs`. Independent human review of
benchmark methodology, schemas and trust boundaries remains required before adoption.
