# Free agent trial

**Question:** does declaration search save an agent tokens? A small open model on GitHub's free runners looks for the same declarations twice: with grep and file reading, then with `find` added. Every token is counted, failed tasks included. No subscription, API key or paid service is used.

**Status: trial, no result yet.** One task per library checks whether a small model can do these tasks at all, and how long they take. Three tasks cannot show a saving.

- **Tasks:** the first declarations of each library in [queries.tsv](../frontier-search/queries.tsv), asked for by meaning. A task succeeds only with the exact name and module. Tasks used in the trial are left out of any later measurement.
- **`find`:** the `text+ops` search of [lexical.py](../frontier-search/lexical.py) over Mathlib, Physlib and PhyslibFrontier at Frontier's pins. It returns 10 declarations with statements. It uses no embeddings or graph.
- **Models:** Qwen3.5 4B and 9B, 4-bit, thinking off, temperature 0, run by llama.cpp. The workflow pins each by digest.
- **Limits per task:** 15 turns, 25 minutes, a 65,536-token context. The arms take turns going first.
- **Accounting:** the harness of [graph-retrieval](../graph-retrieval/agent_harness.py). `input` includes `cached`, the part the server did not have to read again.

## What it cannot show

- What Claude or Codex would save: a small model searches differently.
- What a whole Writer session would save: nothing here is proved, built or reviewed.
- An unbiased success rate: an agent wrote the queries after reading the statements.

## Running it

[The workflow](../../.github/workflows/free-agent.yml) runs on pushes to `experiment/free-agent`, one task per library. Its log and summary hold every answer, tool call and token count. Once it is on `main`, it can also be started by hand with more tasks.
