# Declaration search for Frontier Writers

Experiment of 24 December 2026 for [PhyslibFrontier-meta issue 183](https://github.com/physlib-community/PhyslibFrontier-meta/issues/183): which search should a Writer get, over Mathlib, Physlib and PhyslibFrontier? **Status: proposed queries, not a frozen benchmark.**

## Result

- **Text search with operators spelled out (`text+ops`) does as well as the embeddings** and needs only Python's standard library. MRR@10, embeddings against it: −0.046 (95% interval −0.115 to +0.028).
- **Adding embeddings to it isn't justified here:** +0.007 (−0.036 to +0.053) on the hand-written queries, and +0.017 (+0.008 to +0.027) in docstring recall.
- **Loogle is as good on Mathlib types:** 12 of 14 in the top 10, against 11 for `text+ops`.
- **Grep is a strong baseline:** one pattern found 37 of 42.
- **Meaning alone is weak for Mathlib** in every arm, 2 of 14: 11 of the 14 sampled Mathlib declarations have no docstring.

Answers in the top 10, of 42, all libraries searched together:

| Query form | `text` | `text+ops` | Embeddings | Combined |
| --- | ---: | ---: | ---: | ---: |
| Meaning | 22 | 21 | 24 | 24 |
| Guessed name | 28 | 28 | 31 | 30 |
| Type | 13 | 35 | 24 | 34 |
| At least one of the three (chosen after seeing the results) | 33 | 41 | 37 | 40 |

**Size:** 10 `text+ops` hits with statements take a median 2,005 characters, 4,318 at most. The greps showed a median 802 and a mean 4,206; 5 of 42 reached the Writer's 20,000-character limit. **Speed:** 44 ms median, 182 ms at the 95th percentile; the index builds in 9 to 28 s and takes 36 MB.

## Hourglass: following the graph

`hourglass.py` asks a different question: not "find this declaration" but "show me what I could build this from". It takes the best few hits of text and embeddings together, then follows the declaration graph from them. Each query is a Frontier docstring and sees only what had reached Frontier's main in an earlier commit (`introduced.py`). Its answers are the declarations its code refers to, without those more than 25 Frontier declarations use. Every arm shows 20 declarations.

**On answers read from source, following the graph finds more building blocks, by a narrow margin. On what Lean itself records, the lead is within noise (next section).** Mean share shown, on City's graph of Frontier's own pins:

| Arm | Tuning (131) | Held out (134) |
|---|---|---|
| Hourglass: 5 seeds, all three relations | 0.269 | **0.279** |
| Text and embeddings combined | 0.235 | 0.231 |
| Text alone | 0.218 | 0.223 |
| Control: 5 seeds, then the most used | 0.163 | 0.142 |

Held out, the hourglass beats the combined list by +0.048, 95% interval [+0.0005, +0.096]: 33 queries better, 15 worse. The bar, set before scoring, was a gain of about +0.03 with an interval above zero. It passes, barely. Against text alone: +0.056 [+0.014, +0.098]. Its 20 hits also take about 2,950 characters on the tuning half, against 4,260.

- The best of 32 settings was chosen on the tuning half. The held-out half was scored once, so it must not be used to choose anything again.
- Queries from the same file or commit are not independent, so the true interval is wider than shown.
- It needs embeddings and City's graph as well as the text index. Without a new City run, the graph falls behind Frontier's pins.
- It still misses about 72% of the building blocks, and no agent used it.

Log: `hourglass.log`.

### Against what Lean records

On 25 December City published the graph of Frontier itself, aligned with these Physlib and Mathlib commits. `exact.py` compares it with the reading of the source. Among declarations at most 25 Frontier declarations use, the reading found 8,995 of Lean's 19,774 links (45%), and 17% of its own links are not in Lean's.

Tuning half only, as the held-out half is spent. Each cell is the best of the 32 settings minus the combined list, so it flatters the hourglass:

| Frontier links | Answers read from source | Answers from Lean |
|---|---|---|
| Read from source | +0.034 [+0.002, +0.066] | +0.008 [-0.004, +0.021] |
| From Lean | +0.019 [-0.011, +0.048] | +0.012 [-0.006, +0.033] |

- **Exact links did not help here.** The setting chosen above (5 seeds, all relations, no rarity) even falls below the combined list, to 0.206 against 0.235.
- **The held-out gain above is therefore weak evidence.** Its links and its answers came from the same reading of the source, and may share its errors.
- **Lean's answers are not ideal either.** They include what tactics and elaboration add, such as `Mathlib.Tactic.Linarith.add_neg`, which nobody would look up.
- Text and embeddings combined scores above text alone on both sets of answers (no interval computed).

## Method

- **Pins:** Frontier `9e0e69f`, Physlib `936d36f`, Mathlib `58f6e1a`; frozen Mathlib `e97cead`.
- **Targets:** 14 declarations per library that Frontier's code refers to, in hash order, leaving out those more than 25 Frontier declarations use.
- **Hand-written queries** (`queries.tsv`): each target by meaning, guessed name and type, with one grep and, for Mathlib, one Loogle pattern. Fixed before any arm was scored.
- **Docstring queries:** 300 Frontier docstrings; the answers are the declarations that code refers to.
- **Nothing was tuned here.** The text search's weights come from PhysRAG's tuning queries.

## Limits

- An agent (Claude) wrote the queries, greps and Loogle patterns after reading the statements. That flatters grep, the type queries and Loogle most.
- 42 targets are few, and only the target counts as right.
- References are read from source text, so `h.trans` and lemmas used by `simp` are missed.
- 3,325 Mathlib declarations changed since the frozen index are left out of every arm.
- Loogle ran on its public server, with a newer Mathlib and without Physlib or Frontier. A local one is untested.
- **No agent ran, so nothing here shows a token saving.** Characters are a proxy.

## Running it

`SOURCES` holds checkouts named `mathlib`, `physlib`, `frontier` and `mathlib-frozen` at the commits above; `WORK` is an empty folder. From the repository root, with its environment:

```text
python experiments/frontier-search/records.py SOURCES WORK
python experiments/frontier-search/targets.py WORK SOURCES/frontier
python experiments/frontier-search/prepare.py WORK
python experiments/frontier-search/embed.py FROZEN_INDEX MODELS WORK
python experiments/frontier-search/lexical.py WORK DATABASE SOURCES
python experiments/frontier-search/loogle.py WORK
python experiments/frontier-search/report.py WORK
python experiments/frontier-search/introduced.py WORK FRONTIER_CLONE
python experiments/frontier-search/hourglass.py WORK GRAPH [--final]
python experiments/frontier-search/exact.py WORK BUNDLE
python experiments/frontier-search/hourglass.py WORK GRAPH [--exact-links] [--lean-answers]
```

Logs: `lexical.log`, `loogle.log` and `report.log`. `embed.py` embedded 3,116 texts in 224 s and reused the frozen index `sha256:779ff9e4…` for the rest.
