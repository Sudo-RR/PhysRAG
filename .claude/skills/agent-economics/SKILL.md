---
name: agent-economics
description: Use when estimating, measuring or claiming what an agent spends (tokens, tool calls, bytes read, cost per success) to find and use Lean declarations with or without PhysRAG, or when designing an agent benchmark.
---

# Agent economics

The goal is **inference spent per successful discovery**, failures included, not MRR. Retrieval quality matters only through it.

## Practice

- **Measure real usage when possible:** input, output, cached and reasoning tokens, from the agent's own reported totals, counted once per session.
- **Use the same tasks, model, instructions, revisions and limits** in every arm, and keep conventional tools (grep, reads) in every arm.
- **Count every attempt,** setup failures included. Unknown usage is unknown, not zero.
- **Without real runs,** report tool-response bytes as a labelled proxy. Never convert bytes to tokens or cost.
- **Judge retrieval latency against the whole task,** not an interactive threshold alone. Two seconds of re-ranking is cheap if it saves an agent a file read and a model turn.

## PhysRAG constraints

- **No paid API calls and no API keys.** Subscription-authenticated runs need the maintainer's explicit go-ahead, and must stop if the allowance is exhausted or overflow billing is possible.
- **The existing harnesses:**
  - `experiments/graph-retrieval/agent_harness.py`: scripted, with no model;
  - `subscription_benchmark.py`: Codex over a subscription, on the unpushed branch `codex/subscription-agent-benchmark`.
- **Earlier evidence:**
  - **10 Codex tasks:** grep 10/10 at about 46,000 tokens per success; graph-ranked lookup 9/10 at about 39,900; ordinary lookup incomplete. That's too few tasks to rank the arms.
  - **Proxy:** 4% fewer bytes per success with the graph.
  - **Packets:** half the bytes of an 80-line read.

## Failure modes

- **A naive scripted grep arm** gives inflated gaps. Never claim savings from it.
- **Server-side cache reuse and pretraining familiarity** make small agent runs noisy.
- **A tool schema that rejects agent requests** (the 90-line read) aborts tasks. Return bounded errors instead.

## Checklist

- [ ] Is it real usage, or a labelled proxy?
- [ ] Are all attempts, including failures, in the totals?
- [ ] Is a tokens-per-success interval reported, or is it marked too small to rank the arms?
- [ ] Is no saving claimed for Frontier unless it was measured there?
