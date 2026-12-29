# ADR 0006: Mathlib at Physlib's pin, and two releases kept

- **Status:** Accepted
- **Date:** 2026-12-29
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), recording the maintainer's decision of 29 December 2026
- **Specification:** §4.2, §8.1, §8.3

## Context

[ADR 0005](0005-tiered-lookup.md), accepted on 29 December 2026, rebuilds the lookup's index every six hours from each source's tracked ref, and keeps the 7 newest releases and every one of the last 30 days (decision 4). It can't be rewritten ([README](README.md)).

- **Two Mathlibs.** The index read Mathlib's newest commit (`refs/heads/master` in [config/sources.yaml](../../config/sources.yaml)). Physlib compiles against the Mathlib commit its `lake-manifest.json` pins, and so do projects built on Physlib, such as PhyslibFrontier. On 29 December 2026 the pin was `58f6e1abecd1`, Mathlib v4.37.1 of 18 December, 339 commits behind Mathlib's newest, which needs a newer Lean (v4.38.0-rc2 against Physlib's v4.37.1).
- **What that costs an agent.** A hit can name a Mathlib declaration added or renamed since the pin, which the agent's build doesn't have. Its code then fails to compile.
- **Physlib City** already reads Mathlib at Physlib's pin (its `deploy.yml`, `scripts/mathlib-pin.mjs`).
- **Physlib moves the pin by hand,** when Mathlib makes a release: on 17 August, 20 and 25 September, 15 October, 20 November, and 19 and 21 December 2026 (Physlib's history of `lake-manifest.json`).
- **Releases.** At up to four indexes a day, 30 days of releases is about 120, some 65 GB at 8 December's size (an estimate: 546 MB an index, times 120). Agents use only the newest.

## Decision

Changes ADR 0005's decision 4 on two points. Its other decisions stand.

1. **Mathlib at Physlib's pin.** Each rebuild reads Physlib's newest commit and Mathlib at the commit Physlib's `lake-manifest.json` pins at that Physlib commit, as Physlib City does. `physrag sources resolve` reads the pin, and `physrag dense update --at` reads both sources at those commits. Other sources, named in a run started by hand, are read at their tracked refs.
2. **Two releases kept:** the one in use, and the one before it to go back to, in place of §8.3's 30 days. An experiment that needs an older index keeps its own copy.

## Options considered

- **Mathlib's newest commit,** as before. Most current, but it can name declarations a Physlib build lacks. Rejected.
- **Both, as two Mathlib groups.** Doubles Mathlib's share of the index and of every answer. Not chosen.
- **Retention of §8.3, 30 days.** Kept every release for reproducing past results. The maintainer judged that only the newest matters to agents.

## Consequences

- **Mathlib lags its newest commit** by up to the time between Physlib's updates of the pin, about a month in 2026. A declaration added to Mathlib since then is not found until Physlib moves the pin.
- **A rebuild follows the pin by itself.** When Physlib moves it, the next rebuild reads the new Mathlib, embedding only texts it hasn't embedded before.
- **A rebuild fails, and publishes nothing,** if Physlib can't be resolved or its manifest names no Mathlib on GitHub. The last index stays in use.
- **Past results can't be reproduced from releases** older than the two kept.
- **Tested before acceptance:** [run 52518224650](https://github.com/Sudo-RR/PhysRAG/actions/runs/52518224650) read Physlib `4e76aaeaa484` and Mathlib `58f6e1abecd1`, embedded the 10,445 texts the last index lacked, and packaged the index. It didn't publish, as it ran on a branch.
