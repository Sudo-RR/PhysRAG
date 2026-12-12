# Context engine V2: authoritative index, representations and evidence packets

Experiment of 11 December 2026, on the brief "PhysRAG V2 — Production Context Engine". The model, bge-small-en-v1.5, CPU-only exact NumPy search and the lookup's defaults are unchanged. All figures are on the **tuning** queries of the frozen evaluation (932). Nothing was run on the held-out queries; the frozen V1 index and evaluation files are untouched. Scripts, logs and machine-readable results are in [experiments/context-engine](../experiments/context-engine/README.md).

## Summary

| Question | Answer |
| --- | --- |
| Does an index built from City's authoritative records rank better? | **No.** MRR@10 0.4895 → 0.4794, Hit@10 69.7% → 69.2%. It holds 80,320 more declarations, and those added rows cost more than the corrected rows gain. |
| Does a richer text help bge-small? | **No.** On 150 tuning queries, City's signature and docstring (B) scored 0.463 against V1's lexical text (A) at 0.476. Adding graph context (C) scored 0.434. No full rebuild was made. |
| Do evidence packets cut what an agent reads? | **Yes, in bytes.** The median packet is 1,589 bytes, against 3,161 for an 80-line source read and 14,064 for the whole file. Each packet holds the complete signature, module and import. No agent run measured tokens. |

The research targets (MRR@10 0.65, Hit@10 85%) remain far off. This stack's ceiling looks closer to its current 0.49–0.50 than to 0.65: the coverage and representation levers tried here don't move it.

## Authoritative declaration index (Priority 1)

`experiments/context-engine/build_index.py` builds a dense index in the existing format from City's frozen v1 release (Mathlib `e97ceade`, Physlib `22985cd1`).

**What it keeps:**
- **Kept:** every kernel declaration that isn't private or generated, of kind theorem, definition, structure, class, inductive, instance, axiom or opaque, under the V1 index's roots.
- **Left out:** the Tau Ceti folder, as in V1. Private and generated declarations stay out of the candidates; the graph still has them.
- **Names:** City's exact qualified names, its elaborated signatures and its docstrings replace V1's lexical extraction.

| | V1 (frozen) | V2 |
| --- | ---: | ---: |
| Rows: Physlib, Mathlib | 27,847 + 250,544 | 30,050 + 328,661 |
| Rows in all | 278,391 | 358,711 |
| Names in both | 272,795 | 272,795 |
| Only in this index | 5,596 (lexical misreads, duplicates and nameless rows) | 85,916 (generated twins such as `to_additive`, named instances and others) |
| Tuning queries answerable | 932 | 931 (`BinaryTree` is missing; not traced) |
| Index on disk | 521 MB | 845 MB (vectors 551, evidence 124, texts 112, records 40) |
| Warm lookup p50 / p95, 300 queries | 34 / 67–75 ms | 36 / 40 ms |
| Peak working set | 913 MB | 1,083 MB |

**Text and vectors:** V2's text is V1's for the names V1 holds, so their vectors are reused, and City's (representation B) for the rest. Embedding all 358,711 rows in B would take about 6 hours on this laptop, at about 14 declarations a second. The bounded test below showed B doesn't help, so that rebuild wasn't made.

**What went wrong first:** the first build also left out named instances such as `Rat.instField`, taking them for Lean's automatic names. 21 tuning answers went missing, and the bug was fixed before these figures.

**Tuning results** (`evaluate.log`):

| 932 tuning queries | MRR@10 | Hit@1 | Hit@10 | Recall@200 |
| --- | ---: | ---: | ---: | ---: |
| V1 | 0.4895 | 357 | 650 (69.7%) | 808 (86.7%) |
| V2 | 0.4794 | 346 | 645 (69.2%) | 799 (85.7%) |
| Both cut to the names they share | 0.4925 | 360 | 653 (70.1%) | 808 (86.7%) |

**What the cut shows:**
- **Dropping V1's 5,596 rows City doesn't confirm** helps slightly: +0.003.
- **Adding V2's 85,916 extra rows** costs −0.013. Twins with near-identical text compete with the answer.
- **Where it shows:** the formal-statement sets lose a little (`mathlib-1000` 0.432 → 0.422), and the others stay within ±0.02.

## Representations (Priority 2)

`representation_c.py` takes 150 answerable tuning queries, chosen by hash. For each, V2's best 50 rows of its library form a pool, 6,597 rows in all, and each pool row is embedded in three texts:
- **A:** V1's lexical text (for 5,862 of the pool rows; the rest have B);
- **B:** City's kind and name, the name's words, the module, the docstring and the elaborated signature;
- **C:** B plus a line naming up to three declarations the statement names, most specific first, each with its docstring's first sentence. 6,272 rows got one.

153 C texts reach the model's 512-token limit and are cut there. Each text ranks the same pool, so this compares ordering, not recall.

| 150 queries | MRR@10 | Hit@10 |
| --- | ---: | ---: |
| A | 0.4755 | 100 |
| B | 0.4630 | 100 |
| C | 0.4338 | 95 |

- **B against A:** 18 queries improved and 24 worsened, a change of −0.013 (95% interval −0.051 to +0.023).
- **C against B:** 20 improved and 28 worsened, −0.029 (−0.068 to +0.008).

City's elaborated signatures are no better for this model than the source text, and adding context lowers scores. bge-small seems to match a query mostly to names and docstring words, and longer text dilutes them. Multiple embeddings per declaration weren't tried, because neither variant showed potential.

## Evidence packets (Priority 3)

`physrag context NAME... --index V2 [--graph G] [--budget BYTES] [--prerequisites N]` prints one JSON document for the names asked:
- one packet per declaration of each name: exact name, kind, library, **complete elaborated signature**, module, `import` line, docstring, and the source commit, path and line;
- with a graph: up to N declarations its statement names, from the same revision, most specific first (those fewest declarations refer to);
- **budget:** 4,000 bytes by default, 64,000 at most. Prerequisites go first, then the docstring is cut at a paragraph. A signature is never shortened.

**Over MCP** (11 December 2026), with `physrag mcp --context` and a V2 index; without the flag, the tool list is unchanged:
- **`context`:** up to 20 full names, answered as above, plus the names it couldn't find (`unknown`).
- **`lookup_context`:** the lookup's arguments plus `budget` and `prerequisites`. Returns the hits (re-ranked first when the server runs with `--rerank`) and their evidence under **one shared budget**. Complete signatures come first, in rank order; then docstrings, cut at a paragraph if needed; then prerequisites, each listed once in a shared table, never repeating a hit or an identical signature. A hit whose signature can't fit is named in `unfit`, never shortened.

Opening the evidence checks both files' SHA-256 against the index manifest. HTTP (`physrag serve`) is unchanged. Threat model: T28.

**Packets for the 1,832 tuning answers V2 holds** (`packets.py`, default budget, with the graph):

| UTF-8 bytes | Median | 95th percentile | All 1,832 |
| --- | ---: | ---: | ---: |
| Packet | 1,589 | 3,307 | 3.08 MB |
| 80-line read from the declaration's line | 3,161 | 4,559 | 5.41 MB |
| Whole source file | 14,064 | 43,723 | 32.35 MB |

- **Prerequisites:** 1,693 packets carry some, and no docstring needed cutting.
- **Speed:** a packet takes 0.14 ms median, 0.38 ms at the 95th percentile.
- **What's shown:** a packet answers "what does this declaration state and how do I import it" in about half the bytes of one bounded read.
- **What's not shown:** whether an agent reads less overall, or spends fewer tokens. No agent comparison was run in this budget.


## Final diagnostic corrections (11 December 2026)

The shared budget now measures the complete UTF-8 tool JSON text, including ranked hits,
query/reranker metadata, unknown names, omission identities and the count field itself.
MCP/JSON-RPC transport framing is outside this application-payload budget. Required metadata
that cannot fit raises a tool error suggesting a larger budget or fewer hits. Signatures are
never shortened: a declaration that cannot fit is listed in `unfit`. Docstrings are cut only
at paragraph boundaries, counting JSON escaping and UTF-8 correctly.

Evidence SHA-256 verification is mandatory for context tools even when ordinary lookup's
`--verify` option is absent. Missing evidence and incompatible graph revisions are explicit
tool errors. `physrag mcp --context --context-graph GRAPH` enables checked, revision-matched
prerequisites; it does not enable graph reranking or change the default tool list. Without
this opt-in graph, graph-derived prerequisites are unavailable. The previous MCP implementation
never supplied a graph to its context engine.

Regression evidence: `tests/unit/test_mcp_context.py` and `tests/unit/test_context.py`.


The legacy single-packet API still returns an oversized required signature for backwards
compatibility, but now marks `budget_exceeded: true` and reports its exact compact JSON size.
The shared MCP assembly never uses this exception: it reports `unfit` or a tool error instead.
