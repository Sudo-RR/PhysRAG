# GAPS: PhysRAG V2 context engine

Handover for the brief "PhysRAG V2 — Production Context Engine" (11 December 2026). It lists what is done, what was measured, and what is left, in order. Everything here is experimental: production defaults are unchanged.

## Done and checked

- **Evidence packets: `physrag context`** (`src/physrag/lookup/context.py`, CLI in `src/physrag/api/cli.py`):
  - one JSON packet per exact name, holding the complete elaborated signature, module, `import` line, docstring, source commit and path;
  - with `--graph`, the declarations the statement names, most specific first;
  - byte budget: 4,000 by default, 64,000 at most. Over budget, prerequisites are dropped first, then the docstring is cut at a paragraph. A signature is never shortened.
  - Tests: `tests/unit/test_context.py`. Threat model: T28.
  - The lookup, MCP and HTTP interfaces are unchanged.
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
- **Batching the embedder (32 texts a batch):** no faster than batch 1 on this 14-thread laptop, about 14 texts a second.

## Known limitations

- **No held-out measurement of V2.** The held-out queries were already inspected in earlier work, so they would be continuity only, not untouched evidence.
- **Representation A vectors on new text:** V2 holds V1's vectors for names V1 holds, so it isn't a pure B index.
- **`BinaryTree` (one tuning answer) is missing from V2,** cause not traced. The first build also dropped named instances; fixed.
- **Prerequisites for Physlib declarations** come only from Physlib's own revision. Physlib's references into Mathlib point at Mathlib `fc4f59e`, not the indexed `e97ceade`, so they're left out. A same-name map exists (`same_name_map`), but it's a labelled heuristic and isn't used.
- **`physrag context`** is CLI only: not in MCP or HTTP, and not in `physrag lookup` results. The evidence digests are recorded but not checked when opened.

## Unrun

- **Priority 4, adaptive retrieval:** not started.
- **The subscription agent comparison of packets:** not run. Neither the harness nor `experiments/graph-retrieval/subscription_benchmark.py` (on the unpushed branch `codex/subscription-agent-benchmark`) offers a context tool yet.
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

**Further diagnostics.** Tuning only, existing harnesses, no new dependencies:

1. **A loss table by query form.** Split candidate and ordering losses by query file and by form (a name, a formal statement, prose). Tells which channel to add.
2. **Name channel recall.** BM25 over name parts (NumPy, about 360,000 rows): its recall@200 alone, then the union with dense. This differs from the rejected test, which fused ranks on 42 queries.
3. **Type-head reachability.** For formal-statement misses, how often the answer's signature shares the query's head constants: Loogle-like symbolic search, computed from City's signatures.
4. **Separate representations.** Name words, docstring and signature, each a separate vector, max-pooled per row, in the bounded pool harness (`representation_c.py`). This differs from B and C, which concatenated them.
5. **Twin grouping.** Collapse `to_additive` and other generated twins to one result in V2, as a mask, to recover the −0.013 V2 cost.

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

## Artifact locations

Not in Git: the repository forbids committing indexes.

| Artifact | Where | Rebuild |
| --- | --- | --- |
| V1 frozen index | `runs/eval-index` (this checkout, ignored) | the frozen evaluation pins its digest `sha256:779ff9e4…` |
| V2 index | `runs/v2-index` | `python -I experiments/context-engine/build_index.py <bundle.json> runs/eval-index <models dir> runs/v2-index` |
| City frozen v1 release | the maintainer's extracted copy (about 12 GB) | download the `city-frozen-v1-…` release and check `SHA256SUMS` |
| Graph | `runs/graph-prod` | `physrag graph build` (docs/graph.md) |
| Query vectors | `runs/vectors/{tuning,heldout}-vectors.npy` | `experiments/hierarchical-retrieval` encodes them |
