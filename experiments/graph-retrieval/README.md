# Mathematical knowledge graph: the experiment's scripts

These are the scripts behind the figures of the graph retrieval experiment of 10 December 2026, with the log each one wrote and the machine-readable results in [results](results). [The research report](../../docs/graph-retrieval-report.md) sums the experiment up, and [the join report](../../docs/graph-join-report.md) covers Phase I.

**What they are.**
- **A record, not part of PhysRAG.** Nothing imports them, no test runs them, and coverage doesn't count them.
- **What they use:** `physrag.graph`, `physrag.lookup` and `physrag.dense` from this repository, and a graph built by `physrag graph build`.
- **What they try:** relations, routing, physics conditioning and grouping that the experiment rejected, as well as the ranking it kept, which `src/physrag/graph/rank.py` implements.
- **What they measure:** they report by writing to standard output, on the tuning queries unless the table says otherwise.

**Run as committed.** Every script with a log was run from this folder on 10 December 2026, after it was tidied to pass Ruff, and its log is that run's output. Each was compared with an earlier run from a scratch copy, as the table below notes.

## The scripts

| Script | What it measures | Queries | Log | Results |
| --- | --- | --- | --- | --- |
| [join_classes.py](join_classes.py) | Classes of the index rows City's exact join misses, and City's declarations by indicator | none | [join_classes.log](join_classes.log) | |
| [edge_coverage.py](edge_coverage.py) | Edges by kind and environment against indexed rows | none | [edge_coverage.log](edge_coverage.log) | `results/edge-coverage.json` |
| [exp_a.py](exp_a.py) | Experiment A: which missed answers the graph can reach, by relation, seeds, depth and degree cap | tuning | [exp_a.log](exp_a.log) | `results/exp-a.json` |
| [exp_bc.py](exp_bc.py) | Experiments B and C: each relation and direction as expansion plus a lift, over weights and normalisations | tuning | [exp_bc.log](exp_bc.log) | `results/exp-bc.json` |
| [exp_grid.py](exp_grid.py) | Experiments C, D and E together: graph, module routing, physics-conditioned and overlay signals, over a grid of weights | tuning | [exp_grid.log](exp_grid.log) | `results/exp-grid-tuning.json` |
| [exp_grid.py](exp_grid.py) `held-out` | The six configurations fixed on the tuning evidence | held out | [exp_grid_heldout.log](exp_grid_heldout.log) | `results/exp-grid-heldout.json` |
| [per_file.py](per_file.py) | The grid's change per query file | either | [per_file_tuning.log](per_file_tuning.log), [per_file_heldout.log](per_file_heldout.log) | |
| [exp_f.py](exp_f.py) | Experiment F: plain, graph-ranked and grouped lists of 10 | tuning | [exp_f.log](exp_f.log) | `results/exp-f-tuning.json` |
| [analyze.py](analyze.py) | The held-out table of `physrag quality --graph` against the baseline, with paired bootstrap intervals | held out | [analyze.log](analyze.log) | `results/heldout-analysis.json` |
| [mathlibqr_graph.py](mathlibqr_graph.py) | MathlibQR with and without the graph ranking, through the lookup service | MathlibQR | [mathlibqr_graph.log](mathlibqr_graph.log) | `results/mathlibqr-graph.json` |
| [agent_proxy.py](agent_proxy.py) | §8 proxy: tool-response bytes of a scripted discovery policy, grep against the lookup against the lookup with the graph | held out | [agent_proxy.log](agent_proxy.log) | `results/agent-proxy.json` |
| [agent_harness.py](agent_harness.py) | §8 harness for real agents. Its dry run checks it end to end with a scripted policy in place of a model | held out | [agent_harness_dry_run.log](agent_harness_dry_run.log) | `results/agent-harness-dry-run.json` |
| [latency.py](latency.py) | Warm time per query and peak memory, with or without the graph | tuning | Timings vary from run to run, so it has no log; the report gives both runs | |

[common.py](common.py) is the setup the experiment scripts share: the index, the queries and their cached vectors, the graph, and the join.

[results/quality](results/quality) holds the output of the one held-out measurement through the lookup: `physrag quality --json --graph <graph>` for each of the six query files. The baseline it is compared with is [../hierarchical-retrieval/step3](../hierarchical-retrieval/step3)`/*-base.json`, made the same way without `--graph`.

**How the reruns compare with the first runs.** Apart from timings:
- every log matches its first run line for line, except as noted here;
- `exp_bc.py` first ran on a prototype graph built without the Tau Ceti exclusion. Only its name-map count differs, 18,031 nodes against 17,611, and every result is the same;
- the first `per_file.py` tuning output had the MG rows filtered out;
- `agent_proxy.py` first ran with a grep pattern that `git grep -E` rejects, so its grep arm searched nothing. The pattern is fixed, a failing `git` command now stops the script, and its log is from the fixed version. The two lookup arms were unchanged by the fix.

## Running them

For the subsequent subscription-only real-agent run, see
[subscription-agent-benchmark.md](../../docs/subscription-agent-benchmark.md).
`subscription_benchmark.py --phase smoke` runs one task across A/B/C;
`--phase remaining` requires that smoke gate to pass. `--resume` skips recorded attempts and
never reruns them. `audit_subscription.py` reconciles all 30 records with raw events and verifies
the frozen index files. `claude_subscription.py` probes the secondary CLI's authentication
without making an inference call. The original scripts and dry-run records remain historical.

Each script's docstring gives its arguments. Run them with `python -I` from an environment that has PhysRAG installed with the `dense` extra.

**The inputs:**
- **`<index store>`:** a store whose live index is the one [benchmarks/lookup-evaluation-v1.yaml](../../benchmarks/lookup-evaluation-v1.yaml) names by its digest, `sha256:779ff9e4…`. Any other index gives other figures, and the graph refuses an index at other revisions.
- **`<graph dir>`:** built by `physrag graph build` from City's release `city-frozen-v1-me97ceade1435e4c0bcdcc604f771a524fa375b94-p22985cd1281c320ebf6a3dc30a2032c5b55ae83d` ([docs/graph.md](../../docs/graph.md)). Its digest should be `sha256:6135e584a43d510cf73f2f25396e493db943d4e7ffc03fad771be6651203ea7b`.
- **`<vectors>`:** the cached query vectors `tuning-vectors.npy` or `heldout-vectors.npy`, which the [hierarchical retrieval scripts](../hierarchical-retrieval/README.md) write.
- **`<cache dir>`:** the `--cache-dir` that holds the model.
- **`<repo root>`:** a checkout of this repository.
- **`<overlay>`:** Step 3's overlay, built by `physrag overlay` ([hierarchical retrieval](../hierarchical-retrieval/README.md)).
- **`<mathlib.git>`, `<physlib.git>`:** Git repositories holding Mathlib `e97ceade1435` and Physlib `22985cd1281c`, such as the bare repositories under a PhysRAG cache directory's `snapshots/repos`. The grep arm and the file reads use `git grep` and `git show` on those commits, and run nothing from them.
- **`<MathlibQR.json>`:** `benchmark/MathlibQR.json` of [frenzymath/LeanSearch-v2](https://github.com/frenzymath/LeanSearch-v2) at commit `94f4888cbaf9` (Apache-2.0), SHA-256 `0ce093ebb9da90c046d10b4e50a901edd8237a5aef357df1a3e08f5f5c1a1294`.
- **City's `join.json`:** the output of City's `tools/check_physrag_join.py --bundle <release>/bundle.json --index <index store>`.

**The harness calls no model by itself.** Provider adapters may incur charges. The subsequent
`subscription_benchmark.py` run uses only the installed subscription-authenticated Codex CLI;
see its separate report and fail-closed allowance checks. No paid API adapter was run.

On Windows, keep the paths short: Git refuses some paths in this folder when the checkout's own path is long. `git -c core.longpaths=true` works around it for one command.
