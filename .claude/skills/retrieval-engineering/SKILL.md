---
name: retrieval-engineering
description: Use when changing PhysRAG's candidate generation, scoring, fusion, routing or re-ranking (src/physrag/lookup, src/physrag/dense, src/physrag/graph/rank.py), or proposing a new retrieval channel such as BM25 or type search.
---

# Retrieval engineering

## Practice

- **Separate recall from precision.** Candidate generators set recall@200, and orderers set MRR@10. Report both, per query file.
- **Hybrid retrieval in mature systems** means *independent* channels (dense, sparse over names, symbolic or type), each giving candidates, joined by reciprocal rank fusion or a learned or weighted combination (Haystack `DocumentJoiner`, LeanExplore `fuse_candidates`), then re-ranked by a cross-encoder.
- **Route by query form, not topic:** an exact name, a formal statement or a natural-language concept. Rule routing (Haystack `ConditionalRouter`) needs no model.
- **A cross-encoder can only reorder what it's given.** Its depth caps the gain to Hit@k.

## What PhysRAG has measured

| Change | Result | Where |
| --- | --- | --- |
| Namespace-first ordering | MRR 0.525 → 0.558 on 70 queries | `docs/lookup.md` |
| Cross-encoder over the best 10 (gte-reranker-modernbert-base, full precision) | held out 0.492 → 0.534 MRR; Hit@10 unchanged by construction; 8-bit is worse | `docs/lookup.md`, Re-ranking |
| BM25 rank fusion over name words | worse on 42 tuning queries; with a hand-made dictionary it was better on tuning but worse held out (overfit) | `docs/lookup.md`, Measuring quality |
| Embedding routers by hierarchy | rejected | `docs/lookup.md`, Routing by hierarchy |
| Physics overlay | +0.007 | `docs/lookup.md` |
| Graph lift of type references | held out 0.498 → 0.514; no change on MathlibQR | `docs/graph-retrieval-report.md` |

## Untested hypotheses (with what makes them different)

- **BM25 over names as a separate candidate channel,** measured on recall@200 over the 932 frozen tuning queries. Earlier tests only fused ranks, on 42 queries.
- **Deeper re-ranking (top 50),** to raise Hit@10, not just MRR.
- **Symbolic type search** (Loogle-like patterns over City's elaborated signatures) for formal-statement queries, where dense retrieval is weakest.

## Failure modes

- **Tuning on the held-out set,** or writing dictionaries from tuning misses (seen: overfit).
- **Global fusion that lets one library's scores swamp another's.**
- **Gains on MRR that come from reordering what was already in the top 10,** reported as recall.

## Checklist

- [ ] Is the change to recall, to ordering, or to both? Which metric moves?
- [ ] Is it measured per query file, so concept and formal queries are kept apart?
- [ ] Is it measured on the frozen tuning split, with a bootstrap interval and counts of improved and worsened queries?
- [ ] Latency p95 and peak memory, against 200 ms and 4 GB for interactive search, and against the agent task's total time and spending for agent use?
