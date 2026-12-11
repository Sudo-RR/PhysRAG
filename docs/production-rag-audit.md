# Production RAG audit

11 December 2026. This compares PhysRAG's implementation with established retrieval systems, component by component.

**How to read it:**
- **Proven** means measured on the frozen evaluation or an earlier recorded experiment, with its document named. **Hypothesis** means not yet measured.
- All figures are MRR@10 unless stated. Peers' modules are listed in [.claude/skills/rag-architecture/references/implementations.md](../.claude/skills/rag-architecture/references/implementations.md).
- Production behaviour was not changed for this audit.

## Where answers are lost today

This is the V1 frozen index on the 932 tuning queries ([context-engine](context-engine.md)).

| Stage | Queries | Share |
| --- | ---: | ---: |
| Answer in the top 10 | 650 | 69.7% |
| In the best 200, not the top 10: ordering loss | 158 | 17.0% |
| Not in the best 200: candidate loss | 124 | 13.3% |

**Proven:**
- **Candidate loss is mostly Mathlib:** 120 of the 130 held-out answers missing from the 200 candidates are in Mathlib ([hierarchical-retrieval-report](hierarchical-retrieval-report.md)).
- **The ordering ceiling is high:** oracle routing on tuning reached about 0.63 ([lookup](lookup.md), Routing by hierarchy).

**Hypothesis:** most candidate loss is in formal-statement and concept queries whose words don't occur in the answer's name or docstring. The API-map overlap check supports it for Physlib: none of the 606 API-map queries appears word for word in its answer's indexed text.

## Components

| Component | PhysRAG implements | Already investigated | Established systems | Reusable code | Gap and next experiment |
| --- | --- | --- | --- | --- | --- |
| Source acquisition and parsing | Pinned Git snapshots; lexical declaration reader (V1); City's kernel extraction (V2 experiment) | V2: City confirms 272,795 of V1's names; 5,596 V1 rows are misreads or duplicates (removing them: +0.003). **Proven.** | LeanExplore extracts from the elaborated environment, as City does | `build_index.py`, `graph/city.py` | None blocking. Adopt City names in production when the ranking effect is neutral or better. |
| Chunking and chunk size | One row per declaration; statement capped at 1,500 characters; 512-token limit | V2 representation test: 153 of 6,597 C texts reached 512 tokens | Prose systems split text; code systems (Aider) use definitions as units, as PhysRAG does | n/a | **Proven:** declaration units are right. Declaration units are a reasonable baseline, not a proven optimum. **Hypothesis:** V2's −0.013 comes from near-identical twin texts. Twins are distinct declarations and must stay distinct; the test is whether a query's additive or multiplicative wording separates them. |
| Parent-child and multiple representations | None. One vector per row | Concatenation of signature, docstring and context (B and C): worse. **Proven** for concatenation only | LlamaIndex hierarchical and auto-merging nodes, sentence windows; LeanExplore keeps name and text channels apart | `representation_c.py` pool harness | **Hypothesis:** separate vectors (name words alone, docstring alone, signature alone), max-pooled per row, beat one concatenated text. Pool test first. A structure as a parent of its fields and lemmas: auto-merging test on concept queries. |
| Metadata and enrichment | Module, kind and namespace in the text; overlay of Physlib's Mathlib use; graph | Overlay +0.007; graph lift +0.016 held out, 0 on MathlibQR; graph context in the text: −0.029. **Proven** | GraphRAG community reports and RAPTOR summaries use an LLM, which is out of scope | `graph/store.py`, `graph/rank.py` | Enrichment of *ranking*, not of embedded text, is what has worked. |
| Embedding model | bge-small-en-v1.5, CLS pooling, 512 tokens, query prefix | Models compared at ADR 0004 time; the query prefix helps. **Proven** | LeanExplore uses a hosted embedding service and a 0.6B re-ranker | `dense/embed.py` | bge-small isn't shown to be exhausted. Its representations, separate vectors and channels haven't been tried. Keep it fixed while testing those. |
| Dense, sparse and symbolic retrieval | Dense only, exact NumPy, per library | BM25 *rank fusion* over name words on 42 tuning queries: worse. With a hand dictionary: tuning up, held out down (overfit). **Proven** for that small setting | LeanExplore: BM25 on names plus dense, fused, then re-ranked. Loogle: type-pattern search | `dense/index.py`; no BM25 in the code base | **Hypothesis:** BM25 over name parts as a *separate candidate channel* raises recall@200 on the 932 tuning queries. Diagnostic first: the recall@200 of BM25 alone, then of the union. Symbolic: the share of formal-statement misses whose answer's signature shares its head constant with the query. |
| Query transformation and decomposition | Query prefix only | Dictionary query→name parts: overfit. **Proven** | HyDE and multi-query need an LLM per query (paid, or a local model) | n/a | **Hypothesis:** rule-based decomposition of formal-statement queries (operators to Mathlib name parts, `≤` to `le`) is deterministic and testable. Only with an independent dictionary from Mathlib's naming guide, never from tuning misses. |
| Routing | Exact name first; tier order | Embedding routers by hierarchy: rejected. Oracle ceiling 0.63. **Proven** | Haystack `ConditionalRouter` routes on query features | `lookup/hierarchy.py`, `oracle.py` | **Hypothesis:** routing by query *form* (a name, a formal statement or prose) to different channel weights. Diagnostic: a per-form table of current losses. |
| Re-ranking | Optional cross-encoder over each library's best 10 (gte-reranker-modernbert-base) | Held out 0.492 → 0.534; 8-bit worse; Hit@10 fixed by construction. **Proven** | LeanExplore re-ranks with Qwen3-Reranker-0.6B | `dense/rerank.py` | Measured 11 December on 300 tuning queries: re-ranking the best 50 adds 13 answers to the top 10, with no clear MRR gain over the best 10, at about 10 s a query on CPU. The best 10 cost about 2 s. Judge that against an agent's whole task, not only the 200 ms interactive limit. The strongest measured lever, and it is off by default. |
| Context assembly and compression | `physrag context` packets: budgeted, signature never cut, prerequisites by specificity | Median 1,589 bytes against 3,161 for an 80-line read; grouped context at a fixed budget (Experiment F) was worse than the plain list. **Proven** (bytes only) | Aider's repository map: PageRank plus a token budget; LlamaIndex metadata replacement | `lookup/context.py` | Not in MCP or HTTP; not attached to hits. Next: packets on the best 5 hits in MCP, then the agent comparison. |
| Caching | Models and indexes cached on disk; vectors memory-mapped | Warm p50 36 ms, p95 40 ms, 1,083 MB (V2) | Query-result caches and prompt caching (agent side) | n/a | Not a bottleneck. |
| Security and provenance | Threat model T01–T28; pinned revisions; reviewed City reader; untrusted text in its own fields | Tests linked per threat | The NVIDIA blueprint adds guardrail services | n/a | Evidence digests aren't checked when opened (T28). |
| Evaluation and observability | Frozen evaluation, tuning and held out; per-file tables; bootstrap intervals; MathlibQR | Held-out queries have been read: continuity only | RAGAS uses LLM judges for context precision and recall; NVIDIA measures accuracy against latency | `experiments/*`, `lookup/quality.py` | Missing: a per-stage loss table in `physrag quality`, and a fresh held-out set for the next frozen evaluation. |
| End-to-end agent spending | Scripted proxy harness; 10-task Codex run (unpushed branch) | Grep 10/10 at 45,955 tokens per success; graph lookup 9/10 at 39,882. Too few tasks. **Proven:** small sample | — | `agent_harness.py`, `subscription_benchmark.py` | Packets aren't in any agent arm. Next: add `context` to the harness, then a subscription-only run with the maintainer's approval. |

## Summary

**Proven limitations:**
- Concatenating more text into one bge-small vector hurts.
- Generated twins with near-identical text, added without a way to tell them apart, hurt.
- Embedding routers lose queries.
- Graph lifts help a little, and only on concept queries.

**Hypotheses worth testing,** none tried in the form proposed:
- independent channels: BM25 over names, type-head matching, separate vectors per field;
- deeper re-ranking;
- form-based routing;
- separating twins by the query's wording.

Each is cheap to test on the tuning split with existing harnesses, and none needs a new runtime dependency to diagnose: BM25 over 360,000 short names fits in NumPy.
