# Free agent benchmark

**Question:** does declaration search save an agent tokens? Small open models on GitHub's free runners look for the same declarations with and without it, and every token is counted, failed tasks included. No subscription, API key or paid service is used.

## First trial, 24 December 2026

One task per library, `grep` against `text` ([run](https://github.com/Sudo-RR/PhysRAG/actions/runs/51687363464)). Search used fewer tokens in all six pairs: 15,327 against 84,908 for the 4B model, 38,042 against 85,746 for the 9B. Each solved 1 of 3 with either. Three tasks prove nothing, and are left out below.

## First benchmark, 25 December 2026: plan fixed before it ran

| Arm | Tools |
|---|---|
| `grep` | grep, and reading a file's lines |
| `text` | the same, and `find`: the `text+ops` search of [lexical.py](../frontier-search/lexical.py) |
| `combined` | the same, and `find` as text search fused with embeddings |

`find` is described to the model in the same words in both arms, and returns 10 declarations with their statements from Mathlib, Physlib and PhyslibFrontier at Frontier's pins.

- **Tasks:** 81, 27 per library: declarations Frontier's code uses, in a hash order fixed on 24 December, asked for by meaning. 39 come from [queries.tsv](../frontier-search/queries.tsv) and 42 from [tasks.tsv](tasks.tsv), written on 25 December before any arm saw them. A task succeeds only with the exact name and module.
- **Models:** Qwen3.5 4B and 9B, 4-bit, thinking off, temperature 0, run by llama.cpp, pinned by digest. Each is analysed on its own.
- **Limits per task and arm:** 15 turns, 25 minutes, a 65,536-token context. The arms take turns going first.
- **Primary measure:** the share of tokens (input and output, over all turns) saved against `grep`, summed over all tasks, with a 95% bootstrap interval over tasks.
- **What counts as a saving:** the interval is above zero for both models, and the interval for the change in tasks solved does not go below -10 points. Anything else is reported as not shown.
- **Also reported:** `combined` against `text`, tokens per solved task, tokens the server had not cached, and the saving where both arms solved the task, since giving up early also saves tokens.
- **No changes after the first result:** no task, setting or measure. Jobs that fail for reasons outside the experiment may be rerun; incomplete tasks are counted and left out for every arm.

```text
gh run view RUN --log | python experiments/free-agent/analyse.py
```

### Result

**Text search saves tokens by the rule above, and solves about five times as many tasks. Combined search does not pass: its saving is not shown for the 9B model.** All 486 runs completed ([run](https://github.com/Sudo-RR/PhysRAG/actions/runs/51698711875), data in [results.jsonl](results.jsonl)).

| Model, arm | Solved of 81 | Tokens | Per solved task | Tokens saved against `grep` | Change in solved, points |
|---|---|---|---|---|---|
| 4B `grep` | 4 | 2,187,716 | 546,929 | | |
| 4B `text` | 26 | 1,243,493 | 47,827 | 43.2% [18.9, 61.1] | +27.2 [+17.3, +37.0] |
| 4B `combined` | 25 | 1,279,417 | 51,177 | 41.5% [17.3, 61.0] | +25.9 [+16.0, +37.0] |
| 9B `grep` | 5 | 1,813,904 | 362,781 | | |
| 9B `text` | 25 | 1,250,858 | 50,034 | 31.0% [0.8, 55.7] | +24.7 [+14.8, +34.6] |
| 9B `combined` | 27 | 1,332,775 | 49,362 | 26.5% [-3.9, 51.7] | +27.2 [+16.0, +38.3] |

- **`combined` against `text`:** no difference shown. Tokens saved -2.9% [-56.3, 31.6] for the 4B and -6.5% [-55.4, 26.4] for the 9B.
- **Per task:** `text` used fewer tokens than `grep` on 63 of 81 tasks (4B) and 62 of 81 (9B). The three costliest tasks of an arm take 15 to 32% of its tokens, which is why the intervals are wide.
- **Where both solved the task:** only 4 tasks per model, too few to say anything.
- **Timed out:** 1 or 2 runs per arm. The tokens of the request that timed out are not counted.
- **These models are poor at grep:** they solved 4 and 5 of 81 with it. In the [Codex study](../../docs/context-agent-evaluation.md), on other tasks, grep alone solved 13 of 17 and no saving was shown. The saving for such a model may be smaller or none.
- **The wording may favour search:** many tasks paraphrase a docstring, and `find` indexes docstrings. Grep can read them too.

Again from the data: `python experiments/free-agent/analyse.py < experiments/free-agent/results.jsonl`.
The table reads the tasks in the log's order. In the file's order the resampling differs, and interval ends move by up to about 1 point; no verdict changes. The 9B `text` lower end is close to zero either way (0.8 or 0.6).

## How high the Writer's search ranks the answer

On [fresh.tsv](fresh.tsv): 89 declarations in no earlier test, asked for by meaning, name and type. The queries were committed before any search was scored on them. They were written from the names and statements, without seeing the docstrings, which the search indexes. Scored once ([mrr.log](mrr.log)):

| Asked for by | MRR@10 | In the top 10 |
|---|---|---|
| Meaning | 0.218 [0.150, 0.293] | 44% |
| Name without its namespace | 0.865 [0.803, 0.923] | 96% |
| The same, by grep for the line that declares it | 0.820 [0.747, 0.886] | 92% |
| Type, with other variable names | 0.513 [0.427, 0.604] | 72% |

- **Meaning is weak, and weakest for Mathlib** (0.051, against 0.419 for Frontier).
- **At least one of the three forms finds 87 of the 89.** So the tool now tells the agent to try another form after a miss, not other words.
- **By name it is hardly better than a good grep.**
- **What the models of the first benchmark wrote themselves**, on its 81 tasks: MRR@10 0.344 for each search and 0.035 for each grep, averaged within tasks. This is the search as first ported to the Writer, not the one that ran.
- **Tried on the earlier tasks and dropped, as no gain was shown:** 16 other weightings, and Mathlib's abbreviations as extra words (at most +0.019 [0.000, +0.043]).

## Second benchmark: the Writer's own search, plan fixed before it ran

Two things change: the search is the Writer's `find_declaration` itself, with its description ([the file](writer-declarations.txt), byte for byte), and a stronger model is added.

- **Tasks:** the 89 above, asked for by meaning. **Arms:** `grep`, and `find` (the same tools and the Writer's search).
- **Models:** Qwen3.5 4B and 9B as before, and gpt-oss-20b, reasoning effort low. Limits as before.
- **Primary measure and rule, for each model:** as before. A saving counts if the 95% interval for tokens saved is above zero and the interval for the change in tasks solved does not go below -10 points. "It saves tokens" without naming a model needs all three.
- **Also reported:** MRR@10 of each query the models write, and calls repeated word for word.
- **No changes after the first result,** as before. If gpt-oss-20b does not fit on the runner, that is reported and its jobs are not replaced by another model's.

### Result of the second benchmark

[Run 51795871169](https://github.com/Sudo-RR/PhysRAG/actions/runs/51795871169), 25 December 2026: 534 of 534 task runs finished ([results-2.jsonl](results-2.jsonl)). **The rule passes for all three models.**

| Model | Solved, grep | Solved, find | Tokens, grep | Tokens, find | Tokens saved | Change in solved, points |
|---|---|---|---|---|---|---|
| Qwen3.5-4B | 2 of 89 | 20 of 89 | 3,476,508 | 1,262,724 | 63.7% [47.5, 75.1] | +20.2 [+11.2, +29.2] |
| Qwen3.5-9B | 3 | 23 | 2,660,869 | 1,487,817 | 44.1% [22.3, 61.0] | +22.5 [+14.6, +31.5] |
| gpt-oss-20b | 6 | 37 | 1,596,675 | 815,441 | 48.9% [32.2, 62.6] | +34.8 [+24.7, +44.9] |

| MRR@10 of each query the model wrote | grep | find |
|---|---|---|
| Qwen3.5-4B | 0.039 [0.020, 0.062] | 0.230 [0.162, 0.303] |
| Qwen3.5-9B | 0.031 [0.013, 0.052] | 0.256 [0.183, 0.337] |
| gpt-oss-20b | 0.003 [0.000, 0.008] | 0.265 [0.192, 0.345] |

Checks made after seeing the result, so not part of the rule:

- Counting only tokens the server had not cached, the saving is 48.9% [35.1, 60.1], 35.7% [14.9, 51.4] and 49.4% [35.9, 60.8].
- Without the five tasks that cost grep most, it is 55.2% [36.9, 68.9], 32.8% [8.4, 53.7] and 41.6% [22.2, 57.2].
- **For Mathlib alone the saving is shown only for the 4B model.** For the other two the intervals include zero: 30.1% [-14.3, 59.4] and 32.7% [-12.5, 62.5].
- Where both arms solved the task, `find` also cost less, but that is 1, 3 and 5 tasks.
- Most tasks still fail with `find`: 52 to 69 of 89.
- These models grep badly: they often search for English phrases. In a sample of 40 different patterns per model, 15 to 20 matched nothing. The benchmark also shows only grep's first 100 lines, Mathlib's first. An agent that greps better would save less.

## Third benchmark: PhysRAG's lookup, plan fixed before it ran

Status: written on 28 December 2026. **Question:** does `physrag lookup --combined` save an agent tokens, and is it worth having
over the Writer's own simpler search?

| Arm | Tools |
|---|---|
| `grep` | grep, and reading a file's lines |
| `find` | the same, and the Writer's `find_declaration`, as in the second benchmark |
| `physrag` | the same as `grep`, and PhysRAG's `lookup` as `physrag mcp --combined` serves it: its own description and JSON |
| `physrag short` | the same hits in the same order, cut to two lines each: name and statement, then file and line |

- **Tasks:** the 89 of [fresh.tsv](fresh.tsv), asked for by meaning. **Models and limits** as in the second benchmark. All four
  arms are run again, and take turns going first.
- **Libraries:** the same three at Frontier's pins, for every arm. PhysRAG doesn't index Frontier today; this index, made for
  the test, does.
- **Primary measure and rule, for each model:** as before, `physrag` against `grep`. A saving counts if the 95% interval for tokens
  saved is above zero and the interval for the change in tasks solved does not go below -10 points. "It saves tokens" without
  naming a model needs all three.
- **Is it worth having over `find`?** The same rule for `physrag`, and for `physrag short`, against `find`. If only the short form
  passes, the shipped answer is too long, and that is what to change.
- **Also reported:** tasks solved against `find`, with intervals; tokens not cached; the rank of the answer in each query's hits;
  seconds; and each library by itself.
- **No changes after the first result,** as before. A pilot first ran one task of an earlier benchmark in every arm, to see that
  each model and PhysRAG fit on one runner. It isn't scored.

**The pilot** ([run 52300333028](https://github.com/Sudo-RR/PhysRAG/actions/runs/52300333028)): all three models fit. Its check asked
every arm to finish in time, which was wrong, since running out of time is a result: grep did on the 9B model, and `physrag short`
on the 4B, which had asked for 50 hits a library. The check stopped the run before any scored task. Two changes to the running of
the test followed: the pilot was taken out, and the tasks were split over 30 jobs a model instead of 15, so that four arms
at the full 25 minutes a task fit in a job. The arms, tasks, limits, rules and PhysRAG itself are as planned.

**Lost machines,** decided while the run was going, with nine task runs of one job seen: a job whose runner GitHub shuts down is run
again whole once the run ends, and only the second attempt counts. Qwen3.5-4B's job 11 was the first. A job that fails for any
other reason is reported.

Two gpt-oss-20b jobs failed in other ways and are run again under the same rule, decided before any score was looked at. Job 25's
download of the libraries broke off before its first task. Job 6's runner lost contact with GitHub partway; its log is gone, so
whether the test itself overloaded the machine is unknown.

**Known in advance.** `fresh.tsv` was used before, to score `find` and an earlier `--combined` that had no Frontier descriptions
either. PhysRAG ranked its answers higher there (50.5 against 26.5 by meaning), so better ranks are expected; whether they save
tokens is open. Nothing in PhysRAG was tuned on it. Several comparisons a model are made, without a correction for that. The other
limits below still hold: these are small models, and none of this is a whole Writer session.

## What it cannot show

- What Claude or Codex would save: a small model searches differently.
- What a whole Writer session would save: nothing here is proved, built or reviewed.
- An unbiased success rate: an agent (Claude) wrote the queries after reading the statements.

[The workflow](../../.github/workflows/free-agent.yml) runs when its files change on `experiment/agent-physrag`. Its log holds every answer, tool call and token count.
