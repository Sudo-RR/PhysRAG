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

## Result, 26 December 2026

[Run 52003149349](https://github.com/Sudo-RR/PhysRAG/actions/runs/52003149349); every query's hits are in
[run.jsonl](run.jsonl). `python compare.py report development.jsonl run.jsonl` prints the tables.

**`physrag combined + descriptions` is better than `find` on both sets. PhysRAG's default search is worse on `fresh`.**

| Arm | `fresh` | Minus `find` | Bench | Minus `find` | Seconds a search, median |
|---|---|---|---|---|---|
| `find` | 56.4 | | 36.9 | | 0.06 |
| `find + descriptions` | 55.7 | -0.7 (-2.7 to 1.2) | 49.2 | +12.3 (9.5 to 15.2) | 0.08 |
| `physrag` | 48.7 | -7.7 (-11.7 to -3.7) | 36.1 | -0.8 (-3.7 to 2.3) | 0.05 |
| `physrag combined` | 64.9 | +8.5 (4.6 to 12.3) | 50.9 | +14.0 (11.0 to 17.0) | 3.0 for one library |
| `physrag combined + descriptions` | **66.4** | **+10.0** (6.0 to 13.9) | **64.8** | **+27.9** (24.6 to 31.4) | 4.5 for one library |

`fresh`, `physrag combined + descriptions` against `find`, worked out after seeing the result:

| Asked for by | `find` | PhysRAG | Difference |
|---|---|---|---|
| Meaning | 26.5 | 50.5 | +24.0 (15.7 to 33.0) |
| Type | 53.6 | 62.7 | +9.1 (1.4 to 16.5) |
| Name | 89.1 | 86.1 | -3.1 (-7.4 to 0.7) |

- **By library:** Mathlib +9.7 (2.9 to 16.8), Physlib +11.7 (4.1 to 19.2), Frontier +8.6 (2.3 to 15.3).
- **An agent that tries all three forms** finds the target in ten with either: 87 of 89 with `find`, 89 with PhysRAG.
- **`find + descriptions`** gains on the bench. On `fresh` its Mathlib meaning score rises (6.0 to 17.9) and its Mathlib
  type score falls (21.6 to 8.9).
- **Characters returned, median:** `find` 2,145 for ten hits with statements; PhysRAG's JSON 6,574 for up to five hits a
  library without statements.
- **As the Writer sees it,** all libraries mixed, `find` scores 53.0 on `fresh` and 36.8 on the bench.
- Seconds are of a GitHub runner, and PhysRAG re-ranks each library it searches, so a real search takes several times as
  long as the figure for one library.
