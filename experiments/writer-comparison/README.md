# PhysRAG or the Writer's `find_declaration`?

Status: plan written on 2026-12-26, before either tool was scored on the other's queries.

**Question:** which finds the declaration asked for more often, searching the same libraries at the same commits?

| Arm | What it is |
|---|---|
| `find` | The Writer's `find_declaration` ([declarations.py](https://github.com/Sudo-RR/PhyslibFrontier-meta/tree/feat/writer-find-declaration/Writer/writer) at `4c1a1fe`): keyword search, no model |
| `find + descriptions` | The same, with LeanSearch's descriptions of Mathlib added to the docstrings it indexes |
| `physrag` | The lookup's default search |
| `physrag combined` | `--combined`: meaning and keywords, the best 20 re-ranked |
| `physrag combined + descriptions` | The fourth round's `one keyword index` arm ([leanexplore-bench](../leanexplore-bench/README.md)) |

- **Libraries:** Mathlib, Physlib and PhyslibFrontier at Frontier's pins. PhysRAG doesn't index Frontier today: this
  index, made for the test, does.
- **Queries, two sets.** [fresh.tsv](fresh.tsv): 89 declarations (29 Mathlib, 30 Physlib, 30 Frontier), each asked for by
  meaning, by name without its namespace, and by type with other variable names; only the target counts. And LeanExplore
  Bench's 640 development queries, Mathlib only.
- **Score:** MRR@10 among the hits from the target's library, since PhysRAG answers by library and `find_declaration`
  mixes them. On `fresh`, the mean of the nine cells of library and form; on the bench, the mean of its four buckets.
  `find`'s ten hits as the Writer sees them, all libraries mixed, are reported beside it.
- **Rule:** `physrag combined + descriptions` is better than `find` on a set if the 95% bootstrap interval of the paired
  difference is above zero, worse if below, and otherwise no difference is shown. The same for the other arms.
- **Also reported:** seconds a search, and characters returned, as a stand-in for tokens.

**Known in advance.** The last two PhysRAG arms were chosen on the bench's queries, which favours them there; `fresh` was
in no choice PhysRAG made. An agent (Claude) wrote `fresh` from names and statements, before any search was scored on it.
Queries are given to both tools as written, while an agent would rephrase after a miss. No agent runs, so nothing here
measures the tokens of a Writer session.
