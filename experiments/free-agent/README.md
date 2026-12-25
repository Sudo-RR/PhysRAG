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

## What it cannot show

- What Claude or Codex would save: a small model searches differently.
- What a whole Writer session would save: nothing here is proved, built or reviewed.
- An unbiased success rate: an agent (Claude) wrote the queries after reading the statements.

[The workflow](../../.github/workflows/free-agent.yml) runs when its files change on `experiment/free-agent`. Its log holds every answer, tool call and token count.
