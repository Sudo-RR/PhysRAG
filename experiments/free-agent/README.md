# Free agent benchmark

**Question:** does declaration search save an agent tokens? Small open models on GitHub's free runners look for the same declarations three times, and every token is counted, failed tasks included. No subscription, API key or paid service is used.

| Arm | Tools |
|---|---|
| `grep` | grep, and reading a file's lines |
| `text` | the same, and `find`: the `text+ops` search of [lexical.py](../frontier-search/lexical.py) |
| `combined` | the same, and `find` as text search fused with embeddings |

`find` is described to the model in the same words in both arms, and returns 10 declarations with their statements from Mathlib, Physlib and PhyslibFrontier at Frontier's pins.

## First trial, 24 December 2026

One task per library, `grep` against `text` ([run](https://github.com/Sudo-RR/PhysRAG/actions/runs/51687363464)). Search used fewer tokens in all six pairs: 15,327 against 84,908 for the 4B model, 38,042 against 85,746 for the 9B. Each solved 1 of 3 with either. Three tasks prove nothing, and are left out below.

## The benchmark: plan fixed before it ran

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

## Result, 25 December 2026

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

## What it cannot show

- What Claude or Codex would save: a small model searches differently.
- What a whole Writer session would save: nothing here is proved, built or reviewed.
- An unbiased success rate: an agent (Claude) wrote the queries after reading the statements.

[The workflow](../../.github/workflows/free-agent.yml) runs when its files change on `experiment/free-agent`. Its log holds every answer, tool call and token count.
