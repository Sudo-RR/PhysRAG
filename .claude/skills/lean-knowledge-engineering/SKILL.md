---
name: lean-knowledge-engineering
description: Use when working with Lean declarations, names, signatures, namespaces, modules, imports, revisions or Physlib City's declaration graph in PhysRAG, including joins between the index and the graph.
---

# Lean knowledge engineering

## Facts that shape retrieval

- **Names carry meaning.** Mathlib's naming convention encodes the statement (`mul_comm`, `Finset.sum_le_sum`, `le_of_lt`), and `to_additive` derives the additive twin from the multiplicative one. Names are the strongest lexical signal there is.
- **A signature is the statement.** City's elaborated signature has implicit arguments, universes and instance arguments made explicit, so it's longer and noisier than the source, but exact. It is right for showing a statement; for embedding with bge-small it measured worse than the source text.
- **Most theorems have no docstring.** Concept queries match definitions and structures more easily than theorems.
- **Revisions are identities.** Physlib builds against Mathlib `fc4f59e`, and the index holds Mathlib `e97ceade`. The same name at another revision is a labelled heuristic, never an identity.
- **Instances:** many named instances look automatic (`Rat.instField`) but are what queries target. Only private and generated constants (`_simp_1`, `match_1`, `proof_1`) are internal.

## PhysRAG data

- **Index rows:** `[source, path, line, kind, name]`.
- **The V2 index** adds `evidence.bin`: module, docstring and signature for each row.
- **The graph** (`src/physrag/graph/store.py`): nodes are (environment, name). Edge bits are TYPE, PROOF and VALUE, stored both ways, with private, generated and outside-roots flags.
- **Joins** are by exact (source, name) at matching revisions (`graph/join.py`).
- **Tau Ceti** stays excluded from the index, the graph, walks and returned context.

## Failure modes

- **Treating `fc4f59e` references as references into `e97ceade`.**
- **Filtering instances by name prefix.** This dropped 21 tuning answers in V2's first build.
- **Reading Lean source with regexes** where City's records give the answer.
- **Running `lake` or anything upstream** outside City's isolated workers (AGENTS.md, Security).

## Checklist

- [ ] Are names exact and revision-pinned, and is every cross-revision map labelled as a heuristic?
- [ ] Are private and generated declarations kept out of candidates and packets?
- [ ] Is the Tau Ceti exclusion still applied?
- [ ] Is the join coverage reported (joined, missing by class, duplicates)?
