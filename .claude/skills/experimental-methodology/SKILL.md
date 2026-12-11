---
name: experimental-methodology
description: Use before running or reporting any PhysRAG retrieval or context measurement: choosing the split, the metrics, the comparison, the uncertainty and what may be claimed.
---

# Experimental methodology

## Rules

- **The frozen evaluation** (`benchmarks/lookup-evaluation-v1.yaml`, status frozen) defines the queries, the held-out split and the measures. A changed index or coverage gets a separately versioned evaluation, and V1's results are never edited.
- **Decide on tuning queries only.** The held-out queries have been read in earlier cycles: they are continuity measurements, not fresh validation, and are labelled as such.
- **One variable at a time.** Cut both arms to the same candidate set when isolating representation from coverage (`experiments/context-engine/evaluate.py`, the `-common` arms).
- **Report** MRR@10, Hit@1/5/10 and recall@200, per query file, with counts of queries improved and worsened, and a paired bootstrap 95% interval on the change.
- **Diagnose before building.** Measure the ceiling (an oracle) and where answers are lost before designing a method.
- **Stop** a line of work when its tuning gain is inside the interval and its cost is not small. An inconclusive result doesn't refute the whole technique: say which form was tested.
- **Never invent numbers.** Proxies (bytes) are labelled as proxies, and unknown costs are not counted as zero.

## Detailed protocol

[references/protocol.md](references/protocol.md) has the split rule, the files, the commands, and the reference figures to reproduce before comparing anything.

## Failure modes seen

- **A dictionary written from tuning misses:** better on tuning, worse held out.
- **A fixed candidate-pool test** establishes ranking within the pool, never candidate recall. Answers outside the pool can't be found by it, so a pool result says nothing about the second question.
- **An index row filter bug** (instances) looked like a retrieval loss until the unanswerable queries were counted.
- **Coverage measured at 0%** because an untracked `PhysRAG/` folder hid the package on Windows. Point coverage at `src/physrag` and keep the threshold.

## Checklist

- [ ] Hypothesis, metric and stopping rule written down before running.
- [ ] Baseline reproduced on this machine first.
- [ ] Tuning only; per-file table; interval; counts of improved and worsened.
- [ ] Script, log and JSON committed under `experiments/`, with inputs named by digest.
