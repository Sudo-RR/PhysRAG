# Declaration graph

PhysRAG can import [Physlib City](https://github.com/Sudo-RR/Physlib-knowledge-graph)'s declaration graphs of Mathlib and Physlib into a compact, read-only form. This is experimental: only `physrag quality --graph` reads a graph, and the lookup's default answers don't change. [The join report](graph-join-report.md) says how the frozen release fits the evaluation index, and [the research report](graph-retrieval-report.md) what the graph was tried for and what it changed.

## Making one

1. Download a City graph release, such as the frozen v1 release, into an empty directory. You need `bundle.json`, `SHA256SUMS` and both library archives.
2. Check it: `sha256sum -c SHA256SUMS`.
3. Extract both archives next to `bundle.json`. They expand to about 12 GB.
4. Build the graph: `uv run physrag graph build --bundle bundle.json --out graph`
5. Check it, and join an index's rows to it: `uv run physrag graph check --graph graph --index INDEX`

`--config` names the registry whose roots and exclusions apply (default `config/sources.yaml`).

On a laptop, the frozen v1 release builds in about 4 minutes, with a peak of about 2 GB of memory, into about 300 MB of files.

## Reading the bundle

The build reuses City's own streaming reader, `sdk/physrag_artifacts.py`, which ships in each library archive. PhysRAG imports it only if its SHA-256 is one of `REVIEWED_READERS` in `src/physrag/graph/city.py`, and every library must carry the same bytes. A new City reader must be read before its hash is added.

The reader checks each shard's checksum, provenance and module coverage before yielding it, and the totals after the last one. The importer then checks every field it keeps. Threat T27 in the [threat model](threat-model.md) lists the controls.

## What a graph holds

A **node** is one declaration in one Lean environment: the pair of an environment and an exact Lean name. The same name in two environments is two nodes.

There are three kinds of environment:
- **library:** a library the bundle holds, such as Mathlib at `e97ceade1435`;
- **dependency:** a package a library was built against, as City recorded it. For example, Physlib at `22985cd1281c` was built against Mathlib `fc4f59e577fe`, not the bundle's Mathlib.
- **unknown:** targets whose owner City could not identify, such as Lean core and Batteries, kept per referring library.

A reference from Physlib into its Mathlib leads to a node of the dependency environment, never to the bundle's Mathlib. `same_name_map` matches such nodes to the bundle's Mathlib by exact name, but that's a heuristic: callers must ask for it and label what it produces.

An **edge** is a direct reference from a declaration to a declaration it names. City records three kinds, kept as bits on the edge:
- `TYPE`: named in the declaration's type;
- `PROOF`: named in a theorem's proof;
- `VALUE`: named in another value, such as a definition's body.

One edge stands for every kind of reference between the same two nodes. Adjacency is stored both ways, in compressed sparse row form, sorted by node.

Each node also has:
- flags: in the bundle, private, generated, outside the source's registered roots, has a docstring, has a statement;
- its kernel kind, module, namespace and first source line, where City recorded them.

Source-scanned module imports are kept separately. They say what a module makes available, not what its declarations use.

**Exclusions:** declarations of a module the registry excludes for a source, such as Physlib Alpha's `PhyslibAlpha.Mathematics.TauCeti`, are left out, with every edge to or from them. No walk can pass through them.

## Files

| File | Holds |
| --- | --- |
| `manifest.json` | Libraries, revisions, environment identities, counts, each file's SHA-256 and a digest |
| `names.txt` | Each node's exact name, one per line, in node order |
| `modules.txt`, `module_paths.txt` | Module names and their source paths |
| `namespaces.txt`, `kinds.txt` | Namespace and kernel-kind tables |
| `out_indptr.npy`, `out_indices.npy`, `out_kinds.npy` | What each node refers to |
| `in_indptr.npy`, `in_indices.npy`, `in_kinds.npy` | What refers to each node |
| `node_env.npy`, `node_flags.npy`, `node_kind.npy`, `node_module.npy`, `node_namespace.npy`, `node_line.npy` | Per-node attributes |
| `import_indptr.npy`, `import_indices.npy` | Module imports |

A graph is written to a staging directory and renamed only when complete. `load_graph` checks every file's SHA-256 and the manifest's digest, then the arrays' shapes and ranges, so a graph that fails its checks is never used. It maps the arrays read-only rather than reading them into memory.

## Joining an index

A row `[source, path, line, kind, name]` joins the node of the same exact name in the same source's library, only if the index and the graph hold the same revision of that source. Names are never case-folded, stripped of `_private` or guessed from a line. `physrag graph check --index` reports rows that join, rows that don't, rows that share a name, and joined rows whose file differs from City's.

## Walking

`neighbours` returns the sorted, distinct neighbours of a set of nodes along chosen edge kinds, in one direction. `walk` is a breadth-first walk with fixed limits on depth and nodes, and optionally on degree and on which nodes may be passed through. Nodes found at the same depth are taken in node order, so a truncated walk is the same on every run.

## Ranking with a graph

`physrag quality --graph DIR` measures the lookup with a graph ranking added, the way `--overlay` adds the overlay. It's off unless asked for, and the CLI, MCP and HTTP answers don't use it.

For each Mathlib query, the ranking:
1. takes the lookup's first 10 Mathlib hits, in its own order;
2. follows each one's `TYPE` edges to the indexed Mathlib declarations named in its statement;
3. scores each declaration reached by the sum of 1/rank over the hits that name it, divided by the query's largest such sum;
4. adds up to 200 of the best-scored declarations that aren't already candidates, each with its own cosine similarity;
5. lifts every reached declaration by 0.03 times its score in the lookup's namespace-first ordering.

Nothing is removed, and an exact name is answered before any ranking. `src/physrag/graph/rank.py` holds the settings. They were chosen on the tuning queries of the frozen evaluation, [benchmarks/lookup-evaluation-v1.yaml](../benchmarks/lookup-evaluation-v1.yaml), on 10 December 2026.

Measured once on its 894 held-out queries, with the graph built from City's frozen v1 release:
- MRR@10 rose from 0.498 to 0.514; a paired bootstrap puts the change between +0.008 and +0.024 (95%);
- 53 queries improved and 24 worsened;
- the gain is all in Mathlib's concept queries (`mathlib-undergrad`, `mathlib-overview`), and the formal-statement sets (`mathlib-100`, `mathlib-1000`) lost a little;
- of the 120 held-out Mathlib answers outside the 200 candidates, it brought 2 into the first 10.

The graph must hold every source of the index at the index's revision, or the lookup refuses it. The quality report records the graph's digest and settings.
