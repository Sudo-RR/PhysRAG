# Reference implementations

Modules checked to exist on 11 December 2026. Read the module before borrowing an idea, and reuse code only if its licence allows. None of these is a runtime dependency of PhysRAG, and none may become one without a pull request that says why.

| System (licence) | Module | Mechanism | PhysRAG relevance |
| --- | --- | --- | --- |
| LeanExplore (Apache-2.0, `09be7e229d67`) | `src/lean_explore/search/engine.py`, `scoring.py`, `ranking.py` | BM25 on declaration names plus semantic search, fused, then re-ranked by a cross-encoder (Qwen3-Reranker-0.6B), with log-scaled dependency counts and a fuzzy name score | The closest peer. It has a sparse name channel, which PhysRAG lacks. |
| LlamaIndex (MIT) | `llama-index-core/llama_index/core/node_parser/relational/hierarchical.py`, `retrievers/auto_merging_retriever.py` | Parent and child nodes. Retrieve children, then merge them into the parent when enough siblings hit | A model for retrieving members of a structure and returning the structure. |
| LlamaIndex | `node_parser/text/sentence_window.py` | Embed small units, return them with surrounding context | Embed the signature, return the packet: embedding and returned text are separate. |
| LlamaIndex | `retrievers/recursive_retriever.py` | Hits are references followed to other nodes or retrievers | Like following a hit to its namespace, or to its prerequisites. |
| Haystack (Apache-2.0) | `haystack/components/joiners/document_joiner.py` | Joins candidate lists: concatenation, merge, reciprocal rank fusion, distribution-based fusion | The fusion modes to test for a second channel. |
| Haystack | `haystack/components/routers/conditional_router.py` | Rule-based routing on query features | Routing by query type (name, formal statement, concept), as opposed to the embedding routers already rejected. |
| Aider (Apache-2.0) | `aider/repomap.py` | Tree-sitter definitions and references, PageRank biased toward the files in the chat, binary search to fit a token budget | The model for budgeted, graph-ranked context packets. |
| Microsoft GraphRAG (MIT) | `packages/graphrag/graphrag/graphs/hierarchical_leiden.py`, `index/workflows/create_community_reports.py` | Hierarchical Leiden communities with LLM-written community reports | Communities could be computed from the City graph, but the reports need an LLM, which is out of scope. |
| RAGAS (Apache-2.0) | `src/ragas/metrics/_context_precision.py` | Context precision and recall, judged by an LLM | PhysRAG's answers are known, so rank metrics fit better. Borrow the idea of context precision for packets. |
| RAGFlow (Apache-2.0) | not inspected this cycle: the module paths could not be confirmed | Template chunking, RAPTOR summaries | RAPTOR needs LLM summaries, out of scope. |
