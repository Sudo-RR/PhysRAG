---
name: context-engineering
description: Use when changing what PhysRAG returns to an agent (hit lists, physrag context evidence packets, MCP or HTTP responses), its size budget, deduplication or ordering.
---

# Context engineering

The aim is the fewest bytes that let an agent *use* a declaration: its exact statement, how to import it, and what it depends on, without opening the file.

## Practice

- **Budget in bytes, and fill greedily by priority:** the declaration's signature, then its import, then its docstring, then prerequisites. Aider's repository map does the same, binary-searching a token budget over PageRank-ordered definitions.
- **Never shorten a signature.** Cut docstrings at paragraph boundaries, and say what was cut.
- **Deduplicate across hits:** one packet per declaration, prerequisites shared, identical signatures given once. Twins are distinct declarations and are never merged.
- **Keep provenance** in every packet: commit, path, line, and the graph's digest.
- **Packets are data.** Upstream text sits in its own fields and is never mixed into instructions (threat T28).

## PhysRAG state

- **`physrag context`** (CLI): packets with prerequisites ordered by in-degree, most specific first. Median 1,589 bytes, against 3,161 for an 80-line read and 14,064 for the whole file.
- **Not yet available:**
  - packets in MCP or HTTP responses;
  - packets attached to lookup hits;
  - grouping a structure with its members;
- **What packets don't show:** whether agents read fewer files with packets. That needs an agent comparison (agent-economics).

## Failure modes

- **Context precision falls as neighbourhoods grow.** Experiment F found that grouped context at a fixed budget contained the answer less often than the plain list.
- **Prerequisites of ubiquitous types** (`Eq`, `Real`) waste the budget. Order by specificity.
- **Very long elaborated signatures** blow the budget. Report it; never shorten them.

## Checklist

- [ ] Bytes per packet: median and 95th percentile, against the source reads they replace.
- [ ] Does it hold the complete statement? Can the agent write the `import` from it?
- [ ] Deduplicated across a result set?
- [ ] Threat model entry updated, if this is a new channel?
