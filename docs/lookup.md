# Lookup

`physrag lookup` finds a declaration by its full name or in words. It shows the best hits from each library in a set order: Physlib, then Physlib Alpha, then Mathlib, then Tau Ceti. It is the first piece of [ADR 0005](adr/0005-tiered-lookup.md), which is proposed, and it searches the [dense prototype](dense-prototype.md)'s index.

## Use

```bash
uv run physrag dense fetch --model bge-small-en-v1.5
uv run physrag dense index --model bge-small-en-v1.5 --source physlib --source mathlib --out runs/dense/bge-small
uv run physrag lookup "Poisson bracket" --index runs/dense/bge-small
uv run physrag lookup ClassicalMechanics.poissonBracket --index runs/dense/bge-small
uv run physrag lookup "inner product space" --maths --json --index runs/dense/bge-small
```

| Option | Meaning |
| --- | --- |
| `--maths` (or `--math`) | The question is mathematics: show Mathlib first. The caller decides; PhysRAG does not guess. |
| `-k N`, `--per-library N` | Hits per library, at most 50. The default, 5, is in the order file. |
| `--json` | Print the answer as JSON, for agents. |
| `--order`, `--config` | The order file and the source registry (defaults: `config/lookup.yaml`, `config/sources.yaml`). |
| `--verify` | Check the index files' digests before searching. |

The command needs the `dense` extra (`uv sync --extra dense`), as `physrag dense` does.

Against an index of Physlib alone at commit `22985cd1281c`, `physrag lookup "Poisson bracket of two observables" -k 3` printed:

```text
Searched by words: up to 3 hit(s) per library.

Physlib  physlib@22985cd1281c
   1  0.8017  lemma ClassicalMechanics.poissonBracket_position_position  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:309
   2  0.7996  def ClassicalMechanics.poissonBracket  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:88
   3  0.7983  lemma ClassicalMechanics.poissonBracket_eq_of_hasGradientAt  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:94

Physlib Alpha  physlib@22985cd1281c
   1  0.7816  def PhyslibAlpha.ProbabilisticTheory.AlgState.bracket  PhyslibAlpha/ProbabilisticTheory/StarAlgebra/StateUncertainty.lean:93
   2  0.7779  def GaugeBoson.bracketFam  PhyslibAlpha/ClassicalFieldTheory/GaugeTheory/GaugeBoson/AdjointFamily/Bracket.lean:223
   3  0.7740  lemma ClassicalMechanics.CentralForce.poissonBracket_angularMomentumSq_angularMomentumZ  PhyslibAlpha/ClassicalMechanics/CentralForce/AngularMomentum.lean:204

Mathlib  no declarations in this index

Tau Ceti  no declarations in this index
```

And `physrag lookup ClassicalMechanics.poissonBracket` printed:

```text
Exact name ClassicalMechanics.poissonBracket, found in 1 library(ies).

Physlib  physlib@22985cd1281c
   1  def ClassicalMechanics.poissonBracket  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:88
```

## How a query is answered

- **An exact name answers at once.** If the query, without leading and trailing spaces, is the full name of a declaration, the answer is that declaration, from every library that has it, and nothing else. The model is not loaded.
- **Otherwise, words.** The query is embedded once, and each library's best hits are found by exact search of its rows.
- **Every library is searched,** whatever the others hold, and the groups come in the order. Deciding that a library has no answer would need a score cutoff, and a cutoff needs questions with known answers, which do not exist (ADR 0005).
- **No claim of absence.** A library that the index holds nothing from says "no declarations in this index". A lookup never says a declaration does not exist: the index reads source text, and misses some.

## The order

[config/lookup.yaml](../config/lookup.yaml) sets the order:

| Place | Library | Roots | Source |
| ---: | --- | --- | --- |
| 1 | Physlib | `Physlib` | physlib |
| 2 | Physlib Alpha | `PhyslibAlpha`, `QuantumInfo` | physlib |
| 3 | Mathlib | `Mathlib` | mathlib |
| 4 | Tau Ceti | `TauCeti` | tauceti |

It also names the library a mathematics question puts first, `mathlib`, and the hits per library, 5. Each lookup reads it with the strict reader the registry uses, checks it against [its schema](../src/physrag/lookup/lookup.schema.json), and checks it against the registry:
- library IDs are unique;
- every root it names is a root of that source in the registry;
- every root of every enabled source is in exactly one library, so nothing indexed is left out.

A lookup also checks that every row of the index falls under some library's root. An index built from a different registry is refused, not half-searched.

## Output

The text output is for people. `--json` gives agents the same answer:

| Field | Meaning |
| --- | --- |
| `kind`, `schema_version` | `lookup`, 1. |
| `query` | The query, without leading and trailing spaces. |
| `mode` | `exact` or `words`. |
| `mathematics`, `per_library` | As asked. |
| `index` | The index's digest, model, row count and sample, if it is one. |
| `groups` | One per library, in the order shown: `library`, `name`, `indexed`, `sources` (each with its `commit`) and `hits`. |
| `hits` | `rank`, `library`, `source`, `commit`, `path`, `line`, `kind`, `name`, and `score`, the cosine similarity, or null for an exact name. |

A hit carries a declaration's name, kind and place, never its doc comment or statement. Names and paths are upstream text: the text output replaces every unprintable character in them with a space (threat T04), and agents should treat both outputs as data (T16).

## Limits

- **Declarations from source text.** As in baseline A, declarations made by macros or `variable` binders are missing, and names come from `namespace` blocks, not elaboration. Extraction from elaborated environments is deferred (ADR 0005, decision 3).
- **Tau Ceti is not indexed yet,** so its group says "no declarations in this index". `physrag dense index` without `--source` would include it, read as source text as its policy allows, but no index of it has been built or timed yet. The prototype's estimate for Physlib and Mathlib together is 2.3 hours with bge-small.
- **No measure of quality.** With no labelled queries, nothing measures whether the right declarations come first.
- **Bounds:** a query of at most 1,000 characters, and at most 50 hits per library (T17).
- **One query per run.** The MCP server, next in ADR 0005, will keep the index open between queries.

## Measurements

Taken on 5 December 2026 on the laptop of [docs/dense-prototype.md](dense-prototype.md), with bge-small-en-v1.5: two runs of 20 queries of each kind, in one process per run. Ranges give both runs. The full-size index is the prototype's synthetic one: the real records of Physlib and Mathlib, with random vectors, so its timings are real but its hits are not.

| | Physlib index | Full size (synthetic) |
| --- | ---: | ---: |
| Rows | 29,159 | 292,273 |
| Open the index | 0.25–0.39 s | 0.38–0.72 s |
| Place every row in its library | 0.02 s | 0.36–0.46 s |
| Load the model (words only) | 0.82–1.09 s | 0.76–0.89 s |
| Exact name, median | 0.06–0.07 ms | 0.08 ms |
| Words, median | 14.4–17.5 ms | 35.8–39.3 ms |
| Words, slowest | 64–133 ms | 124–207 ms |

The second run listed every query: in both indexes the first search in words was the slowest, probably because the vectors were not yet in memory, and the rest took 11 to 18 ms on Physlib and 28 to 40 ms at full size. At full size a search in words takes a little longer than `physrag dense search` (about 31 ms), perhaps because each library's rows are scanned separately; that cause is not measured. A whole command adds the start of Python and `uv run`: on the Physlib index, an exact name took 0.95 s and a search in words 1.84 s.
