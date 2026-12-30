# PhysRAG and LeanExplore on 1,000 new Mathlib queries

Status: plan written on 28 December 2026, before any query was written.

**Question.** How well does `physrag lookup --combined` find Mathlib declarations, against LeanExplore's hosted search as it is
today? [LeanExplore Bench](../leanexplore-bench/README.md) can't say fairly: both tools were developed on its queries, and its
LeanExplore run is from November 2026.

## The queries

1,000, 250 of each kind. The answer sought is one declaration, drawn at random.

| Kind | What the writer is asked for |
|---|---|
| `words` | What the declaration says, in plain English |
| `statement` | Its claim in Lean, with other variable names |
| `name` | A guess at its name, or a few keywords, in turn |
| `need` | What to search for at a real use of it in another Mathlib file, with its name blanked out |

- **Declarations:** theorems, definitions, classes and structures that Mathlib's source writes out, in the index of 28 December
  2026. Left out: instances, notation, `to_additive` copies, and every declaration named in an answer of LeanExplore Bench
  (either split), MathlibQR or PhysRAG's own earlier query sets.
- **The writer** is gpt-oss-20b on GitHub's runners. It sees the statement without the name, and never the docstring, because both
  tools search docstrings or descriptions made from them. A query that gives the name away is written again, at most three
  times. A guessed name may be right.
- **A query is kept** if Qwen3.5-9B, which didn't write it, grades the declaration 2 or 3 for it, beside two others from the same file.
- **Both tools must hold the answer.** LeanExplore's own list of the file's declarations says whether it does.
- The first 250 of each kind that pass, in the order drawn, are the set. The run fixes it, and prints its digest, before a job that asks
  either tool can start.

## The tools

- **PhysRAG:** the shipped `--combined` lookup, its Mathlib hits.
- **LeanExplore:** its public search address with default settings, limited to Mathlib, at most 30 requests a minute.

## Scores

- **Strict:** MRR@10, where only the chosen declaration is right. The score is the mean of the four kinds, with 95% intervals from
  10,000 resamples of the queries in each kind. **One tool is better if the interval of the difference excludes zero.**
- **Graded:** a chosen declaration is seldom the only right answer. Every result in either tool's first ten, above the chosen
  one, is graded 0 to 3 by a free model that sees both tools' results mixed, in name order, without knowing whose they are. 2 and 3 count.
- **The judge is tested first,** on the [100 tasks](../leanexplore-bench/grading-check-tasks.jsonl) whose grades are known, by the bar used
  before: it accepts at least 75% of the accepted answers and at least 90% of the rejected ones are rejected. Qwen3.5-9B and gpt-oss-20b
  are both tried, and the one with the higher sum is used. If neither passes, there is no graded score.
- **If the two scores disagree** on which tool is better, that is the result: not shown.
- **Also reported:** each kind; how often the answer is first, and in the first ten; failed requests, which count as misses; and
  the size of the answer each tool gives an agent, on 100 of the queries.

## Known limits

- Queries written by a model aren't an agent's own. `need` is the nearest.
- What LeanExplore was trained on isn't public. The queries are new to it, but the declarations may not be.
- LeanExplore's server may use a paid model that its download doesn't have. This says nothing about running it locally.
- Mathlib only: nothing here is about Physlib or Frontier, or about tokens an agent saves.
- The writer and the judge are small models. A wrong query is a miss for both tools.

A pilot of 40 other declarations is written first, to time the work and to correct the prompts. It is never scored.

## The pilot, 29 December 2026

[Run 52411915449](https://github.com/Sudo-RR/PhysRAG/actions/runs/52411915449). No search tool had been asked anything.

- **Queries:** 17 of 20 `words` and `statement` queries were accepted, but only 8 of 20 `name` and `need` ones. Many of those were broken
  names or held filler such as "Lean4 Mathlib", and most `need` queries guessed a name. The prompts now have an example each, `need`
  asks for plain words, and a query with a library's name, or a `need` query with a name in it, is written again. The same 40 are written
  again to check this.
- **Judges:** neither passed. gpt-oss-20b accepted 70 of 100 accepted answers and rejected 279 of 302 rejected ones (92.4%);
  Qwen3.5-9B 75 and 251 (83.1%). gpt-oss-20b gets **one more try,** with its reasoning effort raised from low to medium. If that fails there is
  no graded score. It is the third attempt on the same 100 tasks, so a narrow pass would flatter it a little.

**The second pilot** ([run 52415868140](https://github.com/Sudo-RR/PhysRAG/actions/runs/52415868140)), the same 40 declarations: accepted were 9 of 10 `words`, 7
`statement`, 4 `name` and 7 `need`. So 450, 500, 1,300 and 900 are drawn. If a kind still ends under 250, it is scored as it is, and the run
stops if one has fewer than 150. Name guesses are the weakest kind: what is kept leans towards declarations whose names are easy to guess.

The whole run then goes by itself: write, accept, fix the set, ask both tools, score, and grade. The grades are used only if the judge
passed its last test, whose result wasn't known when the run started.

**The judge failed its last test,** so by the rule above there is no graded score: with medium effort it accepted 73 of 100 accepted answers,
where 75 are needed, and rejected 279 of 302. The strict score decides alone.

**The full run,** [52418013512](https://github.com/Sudo-RR/PhysRAG/actions/runs/52418013512): of 3,150 queries, 2,168 were accepted (308 `words`, 402
`statement`, 709 `name`, 749 `need`). It then stopped on an error in the script that asks LeanExplore for a file's declarations, before any
query was sent to either tool. A second run fixes the set from those same queries and asks both.
