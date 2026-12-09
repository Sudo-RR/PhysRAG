# Hierarchical retrieval: the experiment's scripts

These are the scripts behind the figures of the hierarchical retrieval experiment of 9 December 2026, with the log each one wrote. [The report](../../docs/hierarchical-retrieval-report.md) sums the experiment up. [docs/lookup.md](../../docs/lookup.md#routing-by-hierarchy) gives each step.

**What they are.**
- **A record, not part of PhysRAG.** Nothing imports them, no test runs them, and coverage does not count them.
- **What they use:** `physrag.lookup` and `physrag.dense` from this repository.
- **What they try:** methods the experiment rejected, such as routers and graph expansion, which are not built into PhysRAG.
- **What they measure:** they report by printing, on the tuning queries unless the table below says otherwise.

**Tidied after they ran.** On 9 December 2026, after the runs, the scripts were changed to pass Ruff:
- printing goes through a small `show` helper;
- long lines are wrapped;
- `assert` checks became explicit exits;
- imports moved to the top;
- `zip` calls name `strict=False`.

Each script was then run again on the same inputs, and its output matched its log except for timings.

## The scripts

| Script | What it measures | Reported in | Log |
| --- | --- | --- | --- |
| [step2/routing.py](step2/routing.py) | Prototype routing: routing recall at each level, and the prototype prior | [Routers tried](../../docs/lookup.md#routers-tried) | [routing.log](step2/routing.log) |
| [step2/density.py](step2/density.py) | Neighbour votes: routing recall, and the votes as a prior | Routers tried | [density.log](step2/density.log) |
| [step2/fusion.py](step2/fusion.py) | Rank fusion with routed branches, with a perfect router and with neighbour votes | Routers tried | [fusion.log](step2/fusion.log) |
| [step2/linear.py](step2/linear.py) | A linear framework router for each library, and fusion with it. Training takes minutes | Routers tried | [linear.log](step2/linear.log) |
| [step2/where.py](step2/where.py) | Where neighbour votes route rightly, against how well the lookup already ranks | Routers tried | [where.log](step2/where.log) |
| [step3/overlay.py](step3/overlay.py) | Bounded priors from the Mathlib that Physlib uses, and candidate fusion | [Mathlib that Physlib uses](../../docs/lookup.md#mathlib-that-physlib-uses) | [overlay.log](step3/overlay.log) |
| [step3/within.py](step3/within.py) | The chosen prior added among the 200 candidates, against before they are chosen | Mathlib that Physlib uses | [within.log](step3/within.log) |
| [step3/tabulate.py](step3/tabulate.py) | The held-out table, from the `physrag quality --json` runs below | Mathlib that Physlib uses | [tabulate.log](step3/tabulate.log) |
| [step3/latency.py](step3/latency.py) | Warm time per query and peak memory, with or without the overlay | Mathlib that Physlib uses | Its timings vary from run to run, so it has no log |
| [step4/graph_headroom.py](step4/graph_headroom.py) | How many missed answers one hop along City's references reaches | [Expanding along dependencies](../../docs/lookup.md#expanding-along-dependencies) | [graph_headroom.log](step4/graph_headroom.log) |
| [step4/graph_expand.py](step4/graph_expand.py) | Bounded expansion, same library and cross-library | Expanding along dependencies | [graph_expand.log](step4/graph_expand.log) |
| [step4/graph_overlay.py](step4/graph_overlay.py) | Cross-library expansion on top of the overlay | Expanding along dependencies | [graph_overlay.log](step4/graph_overlay.log) |
| [report/heldout.py](report/heldout.py) | Candidate recall by depth, and one top 10 for all libraries. Held-out queries, the lookup as it is | [The report](../../docs/hierarchical-retrieval-report.md#results) | [heldout.log](report/heldout.log) |
| [report/apimap_overlap.py](report/apimap_overlap.py) | How much each API-map query shares with its answers' indexed text | [The report](../../docs/hierarchical-retrieval-report.md#the-evaluation) | [apimap_overlap.log](report/apimap_overlap.log) |
| [mathlibqr/score.py](mathlibqr/score.py) | The lookup on MathlibQR, with one top 10 and per library, with and without the overlay | [The report](../../docs/hierarchical-retrieval-report.md#external-benchmarks) | [score.log](mathlibqr/score.log) |
| [mathlibqr/missing.py](mathlibqr/missing.py) | Why MathlibQR targets are missing from the index | The report | [missing.log](mathlibqr/missing.log) |

`step3/*-base.json` and `step3/*-overlay.json` are the output of the one held-out measurement of the overlay. Each comes from `physrag quality --json --queries <file>`, without and with `--overlay`, for each of the six query files.

The Step 4 scripts each repeat the same setup and graph-building code, because each was run as one file.

## Running them

Each script's docstring gives its arguments. Run them with `python -I` from an environment that has PhysRAG installed with the `dense` extra, for example:

```bash
uv run python -I experiments/hierarchical-retrieval/step4/graph_expand.py \
  <index store> <cache dir> . <native.jsonl>
```

**The inputs:**
- **`<index store>`:** a store whose live index is the one [benchmarks/lookup-evaluation-v1.yaml](../../benchmarks/lookup-evaluation-v1.yaml) names by its digest. Any other index gives other figures.
- **`<cache dir>`:** the `--cache-dir` that holds the model. The scripts also keep query vectors in a folder `hier` beside it: `tuning-vectors.npy`, `heldout-vectors.npy` and `baseline-ranks.npy`. Create that folder first.
- **`<repo root>`:** a checkout of this repository.
- **`<native.jsonl>`:** from Physlib City's artifact `native-full-evidence`, run 47640708366 of 6 December 2026 (City commit `dc3edc8997f5`), checked against its `native.sha256`. GitHub keeps such artifacts for 14 days. A later run of City at Physlib `22985cd1281c` gives the same file only if City's extractor has not changed.
- **`<overlay.json>`:** built from that file by `physrag overlay`.
- **`<MathlibQR.json>`:** `benchmark/MathlibQR.json` of [frenzymath/LeanSearch-v2](https://github.com/frenzymath/LeanSearch-v2) at commit `94f4888cbaf9` (Apache-2.0). It is 115,281 bytes, with SHA-256 `0ce093ebb9da90c046d10b4e50a901edd8237a5aef357df1a3e08f5f5c1a1294`.

**Long paths on Windows.** A path over 260 characters fails to open, so keep the inputs in short paths.

**Untrusted files.** City's file and MathlibQR's are untrusted data. The scripts parse them as JSON and run nothing from them. Keep each in a directory of its own. [docs/threat-model.md](../../docs/threat-model.md) T26 says how City's is treated.
