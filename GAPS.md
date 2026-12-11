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

## Next steps, in order

1. **Add `context` to the MCP server and to the agent harness,** then run a small subscription-only comparison: grep and reads, against lookup, against lookup with packets. The packet's byte saving is the most promising lever for agent cost.
2. **Return packets for a lookup's top hits** (`physrag lookup --context`), so one call gives ranked names and their statements.
3. **Measure MathlibQR on V2.** If coverage helps there, try V2 minus generated twins, to keep the instances and drop the near-duplicates. That's a mask, not a rebuild.
4. **Priority 4:** exact-name routing already exists. The cheapest next test is a lexical score (name-word overlap) only for queries that look like formal statements, where the graph ranking lost.


## Artifact locations

Not in Git: the repository forbids committing indexes.

| Artifact | Where | Rebuild |
| --- | --- | --- |
| V1 frozen index | `runs/eval-index` (this checkout, ignored) | the frozen evaluation pins its digest `sha256:779ff9e4…` |
| V2 index | `runs/v2-index` | `python -I experiments/context-engine/build_index.py <bundle.json> runs/eval-index <models dir> runs/v2-index` |
| City frozen v1 release | the maintainer's extracted copy (about 12 GB) | download the `city-frozen-v1-…` release and check `SHA256SUMS` |
| Graph | `runs/graph-prod` | `physrag graph build` (docs/graph.md) |
| Query vectors | `runs/vectors/{tuning,heldout}-vectors.npy` | `experiments/hierarchical-retrieval` encodes them |
