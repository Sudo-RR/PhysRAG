# PhysRAG

Versioned, agent-first retrieval infrastructure for formalised mathematics and physics: Physlib, Mathlib and other approved Lean repositories.

**Status:** pre-alpha, in Stage 1 of the [specification](SPECIFICATION.md). There is no hosted search service yet. The repository holds the development scaffold, the `physrag doctor` environment check, the source registry ([config/sources.yaml](config/sources.yaml)) with its validator, `physrag sources resolve`, the [benchmark groundwork](benchmarks/README.md), a [dense retrieval prototype](docs/dense-prototype.md), the [lookup](docs/lookup.md) built on it with its MCP server, architecture decision records in [docs/adr](docs/adr/README.md), and the [threat model](docs/threat-model.md).

**Main result, 27 December 2026:** the lookup's combined search (`--combined`) scores 66.0 out of 100 on the 640 development queries of [LeanExplore Bench](https://arxiv.org/abs/2612.00494), a public benchmark of Lean search engines. It reads LeanSearch's published descriptions of Mathlib, without which it scores 51.8. The default search scores 36.2, LeanExplore 50.6 and the best public engine, Lean Finder, 84.2. This isn't confirmed on the benchmark's test split yet ([details](docs/lookup.md#combined-search)).

**Direction, proposed 5 December 2026:** [ADR 0005](docs/adr/0005-tiered-lookup.md) narrows the goal to a lookup for agents that searches Physlib, then Physlib Alpha, then Mathlib, and is kept current automatically. On 8 December 2026 the maintainer removed Tau Ceti, which they do not trust: PhysRAG no longer fetches, reads or indexes it, and leaves Physlib Alpha's own `TauCeti` folder out of the index.

## Development

You need [uv](https://docs.astral.sh/uv/) and git. uv installs Python 3.12 if it is missing.

```bash
uv sync --locked
uv run physrag doctor
uv run physrag sources validate --config config/sources.yaml
uv run ruff format --check
uv run ruff check
uv run mypy
uv run pytest
```

## Resolving the sources

```bash
uv run physrag sources resolve            # text summary
uv run physrag sources resolve --json     # full evidence
```

This pins each source to exact commits and reads its `lean-toolchain`, Lake configuration and `lake-manifest.json`, then fetches every locked dependency commit. It uses Git only: it never checks out, builds or runs anything from the repositories. A source marked to be built only from audited tags is resolved only to tags its policy allows ([src/physrag/policy](src/physrag/policy/__init__.py)); no source in the registry is marked so today. Git objects and the tag ledger are cached in `.cache/physrag`; choose another place with `--cache-dir`. On Windows, Git refuses repository paths longer than 220 characters, so a checkout in a deeply nested folder needs a shorter `--cache-dir`. The first run downloads about 150 MB and takes a few minutes. Later runs take well under a minute.

## Benchmark groundwork

```bash
uv run physrag benchmark tasks --out runs/tasks.json
uv run physrag benchmark baseline-a --queries benchmarks/queries/smoke.yaml --out runs/baseline-a.json
```

The first lists candidate historical tasks from the sources' Git history and draws them under the selection rules in [benchmarks/rules](benchmarks/rules/v1.yaml). The second runs baseline A, grep and read, on pinned commits, and prints a digest that a rerun must reproduce. Both use Git only. The rules are proposed, not frozen, so nothing drawn under them is for evaluation yet. [benchmarks/README.md](benchmarks/README.md) explains the rules and the formats, and how the external category is filled out with Physlib tasks that a person labels as reusing Tau Ceti material. ADR 0005 dropped this program. Since Tau Ceti left the registry on 8 December 2026, `benchmark tasks` with these rules stops with "the rules name sources the registry lacks: ['tauceti']"; the rules are kept as they were.

## Lookup

```bash
uv run physrag dense fetch --model bge-small-en-v1.5
uv run physrag dense download --store runs/lookup
uv run physrag dense update --store runs/lookup --source physlib --source mathlib
uv run physrag lookup "Poisson bracket" --index runs/lookup
uv run physrag lookup ClassicalMechanics.poissonBracket --index runs/lookup
uv run physrag lookup "inner product space" --maths --json --index runs/lookup
uv run physrag mcp --index runs/lookup
uv run physrag dense fetch --model qwen3-embedding-0.6b --model gte-reranker-modernbert-base \
  --model mathlib-descriptions --model ranked-trees
uv run physrag mcp --index runs/lookup
uv run physrag serve --index runs/lookup
uv run physrag quality --index runs/lookup
uv run physrag quality-sets --index runs/lookup
uv run physrag quality-oracle --index runs/lookup
uv run physrag overlay --native runs/native-full-evidence --out runs/overlay.json
uv run physrag quality --index runs/lookup --overlay runs/overlay.json
```

`dense fetch` downloads the pinned model, which a lookup in words needs. `dense download` makes the index that a workflow builds on GitHub every six hours, and publishes as a release of this repository, a store's live index, after checking every file against its manifest. `dense update` builds the index on this machine instead, and keeps it current: when a source's tracked ref moves, it reads the declarations again, embeds only texts the last index lacks, and switches to the new index in one step, keeping the previous one for `physrag dense rollback`. `lookup` finds a declaration by its full name or in words, in that store or in an index built by `physrag dense index` below. The answer groups the best hits by library, in the order of [config/lookup.yaml](config/lookup.yaml): Physlib, then Physlib Alpha, then Mathlib. `--maths` puts Mathlib first. A full name answers at once, from every library that has it, without loading the model. `--json` gives agents the same answer, with each hit's library, source, commit, path and line. `mcp` serves that answer to agents as a tool over the Model Context Protocol, on standard input and output: it keeps the index and the model open between queries, and follows the store's live index. `serve` gives the same answer over HTTP, on this machine only unless told otherwise. `quality` measures how often the 70 queries of [benchmarks/known-answers.yaml](benchmarks/known-answers.yaml) find their known answers. `quality-sets` builds 1,756 more such queries, in [benchmarks/query-sets](benchmarks/query-sets), from Mathlib's theorem lists and Physlib's API maps. `quality-oracle` measures how much better the lookup could rank if it knew where in the libraries each answer sits, before anything is built to guess it. `overlay`, an experiment, counts which Mathlib declarations Physlib refers to, from a downloaded copy of [Physlib City](https://github.com/Sudo-RR/Physlib-knowledge-graph)'s declaration metadata, and `quality --overlay` measures the lookup with those lifted a little in Mathlib's ranking. With the ranked lookup's models and trees fetched, and an index from 30 December 2026 or later, the lookup is the ranked lookup by default ([ADR 0007](docs/adr/0007-ranked-lookup.md)); `--plain` asks for the plain search. `--rerank`, off by default, reorders each library's 10 best hits with a second model, `gte-reranker-modernbert-base`. `--combined`, also off by default, adds a keyword search and descriptions of Mathlib, and re-ranks 20: the best answers, and the slowest. [docs/lookup.md](docs/lookup.md) describes the rules, the output, both servers, quality and the measurements.

## Dense retrieval prototype

```bash
uv run physrag dense fetch --model bge-small-en-v1.5
uv run physrag dense index --model bge-small-en-v1.5 --source physlib --out runs/dense/bge-small
uv run physrag dense search --index runs/dense/bge-small --text "Poisson bracket"
uv run physrag dense search --index runs/dense/bge-small --queries benchmarks/queries/smoke.yaml --out runs/dense-bge-small.json
```

A prototype for measuring embedding models before one is chosen. `fetch` downloads a model's ONNX graph and tokenizer at a pinned revision and checks each file's SHA-256; nothing from the model's repository runs. `index` reads the declarations under the sources' roots at pinned commits, as baseline A does, and embeds a short text for each on the CPU; `--sample N` embeds a seeded sample of at most N declarations per source, to time a model on a large source without embedding all of it. `search` compares the query with every vector, so its results are exact. Models are kept in `.cache/physrag/models` and indexes in `runs/`; neither is committed. The commands need the `dense` extra (`uv sync --extra dense`), which the development environment already has. [docs/dense-prototype.md](docs/dense-prototype.md) describes the design and the measurements so far.

Agents working on this repository: read [AGENTS.md](AGENTS.md) first.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
