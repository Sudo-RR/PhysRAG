# ADR 0005: A tiered lookup, kept current

- **Status:** Accepted
- **Date:** 2026-12-08
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review; first drafted 5 December 2026, redrafted 8 December 2026
- **Specification:** §1, §3, §4.3, §6.2, §6.3, §7.1, §8.3, §9.3, §10, §12, §14

## Context

The [specification](../../SPECIFICATION.md) describes a large product:
- twelve mandatory deliverables, D01 to D12 (§3);
- every declaration extracted from elaborated environments, built in isolated workers (§4.3);
- six retrieval paths and four query modes (§6.2, §6.3);
- a benchmark of 1,200 held-out queries and 150 historical agent tasks, with pooled human relevance judgements, agent experiments and fourteen release gates (§10);
- production targets for latency under load, a 72-hour soak test, availability and recovery (§10.6).

PhysRAG has one human maintainer. Much of §10 needs human judgement at a scale one person cannot supply:
- the external reuse tasks alone need between 56 and 322 labels, by the generator's run on 5 December 2026 ([benchmarks/README.md](../../benchmarks/README.md#labelling));
- pooling every system's top 20 results for each test query is estimated at tens of thousands of judgements. That figure is an estimate, never measured.

### What the maintainer decided

- **5 December 2026: a lookup, and little else.** They gave the order in which to look: Physlib; if not there, Physlib Alpha; if not there, or if it is a mathematics question, Mathlib; if not there, Tau Ceti. Asked how to handle the "if not there" steps and how much of the specification to keep, they chose:
  - a grouped list, the best hits from every library in that order, rather than stopping at the first library with a hit;
  - a lookup tool for agents, on the command line and over MCP, rebuilt automatically when the libraries change. The benchmark program, the agent experiments and the production targets go.
- **5 December 2026: the model.** They chose bge-small-en-v1.5 for the lookup and its rebuild.
- **8 December 2026: no Tau Ceti.** They removed Tau Ceti from the lookup and from the source registry, because they do not trust it. PhysRAG no longer fetches, reads or indexes it. Physlib Alpha's `Mathematics/TauCeti` folder, 428 declarations in namespace `TauCeti` at Physlib commit `d0fd66544a9d`, is left out through the registry's `exclude` list (pull request 18).
- **8 December 2026: a way to measure.** They asked for a way to tell whether a change to the ranking helps. That became the known-answer set and the query sets of decision 6 (pull requests 19 and 22).
- **8 December 2026: how others get the index.** They chose the free option: the scheduled rebuild publishes the index as GitHub release assets, and each user downloads it and runs the lookup on their own machine. Nothing is hosted, and nothing is paid for.
- **29 December 2026: accepted, and more often.** They accepted this record, turned publishing on, and asked for a new index every six hours instead of once a day.

### What exists on 8 December 2026

| Part | What it does | Pull requests | Described in |
| --- | --- | --- | --- |
| `physrag lookup` | The grouped lookup of decision 1 | 13, 21, 25 | [docs/lookup.md](../lookup.md) |
| Scheduled rebuild | Keeps the index current on GitHub Actions, once a day | 14, 15 | [The scheduled rebuild](../lookup.md#the-scheduled-rebuild) |
| `physrag mcp` | The lookup as an MCP tool, on standard input and output | 16 | [For agents: MCP](../lookup.md#for-agents-mcp) |
| `physrag serve` | The lookup over HTTP, on 127.0.0.1 by default | 17 | [Over HTTP](../lookup.md#over-http) |
| `@[to_additive]` names | Mathlib's additive declarations, named from source text | 20 | [Limits](../lookup.md#limits) |
| `physrag quality`, `quality-sets` | 70 known-answer queries and 1,756 query-set queries | 19, 22 | [Measuring quality](../lookup.md#measuring-quality) |
| `--rerank` | Reorders each library's 10 best hits with a cross-encoder | 25, 26 | [Re-ranking](../lookup.md#re-ranking) |

The registry ([config/sources.yaml](../../config/sources.yaml)) tags each root:

| Source | Root | Tier |
| --- | --- | --- |
| physlib | `Physlib` | reviewed |
| physlib | `PhyslibAlpha` | alpha |
| physlib | `QuantumInfo` | alpha |
| mathlib | `Mathlib` | reviewed |

## Decision

Proposed:

### 1. The product is a tiered lookup

A query returns its hits grouped by library, in this order:

| Place | Library | Roots |
| ---: | --- | --- |
| 1 | Physlib | `Physlib` |
| 2 | Physlib Alpha | `PhyslibAlpha`, `QuantumInfo` |
| 3 | Mathlib | `Mathlib` |

- **Each group** holds that library's best hits, 5 by default.
- **A mathematics question** puts Mathlib first; the others keep their order. The caller, usually an agent, says when a question is mathematics. PhysRAG does not guess.
- **An exact name answers at once.** A query that is the full name of a declaration returns that declaration, from every library that has it, in the same order, before any search in words.
- **No claim of absence.** A lookup never says a declaration does not exist. With no exact match it returns the groups as they are, and every result names the library and commit it came from (§6.3).

The order is a setting, [config/lookup.yaml](../../config/lookup.yaml), so it can change without code.

### 2. What a library is searched with

- **Exact names,** from the declaration records.
- **Words,** with one text embedding model, bge-small-en-v1.5, the text slot of [ADR 0004](0004-retrieval-models.md): each library's 200 nearest rows by exact search of the vectors.
- **A namespace boost.** A declaration whose name is the namespace of n of the other hits gains 0.01 × ln(1 + n), so a query about a concept finds the concept itself. The weight was chosen on the tuning queries of decision 6 (pull request 21).
- **Optional re-ranking.** `--rerank` reorders each library's 10 best hits with the cross-encoder gte-reranker-modernbert-base. It is off by default: on one laptop a query took 7.4 to 13.6 seconds with it, the model's load included, and the model is 599 MB (pull request 25).
- **No lexical search for now.** Fusing the ranks with a BM25 score over name words was worse on the tuning queries; with a hand-written dictionary of Mathlib's name parts it was better on the tuning queries but worse on the held-out ones ([Measuring quality](../lookup.md#measuring-quality)).

### 3. Declarations come from source text first

The lookup reads declarations from source text, as baseline A and the prototype do, rather than from elaborated environments:
- **Gained:** nothing is built or run, so no isolated build workers are needed.
- **Lost:** declarations made by macros, `variable` binders or most attributes are missing, and a statement is the source text up to its first `:=`, not its elaborated type.
- **Partly recovered:** Mathlib's `@[to_additive]` declarations, such as `add_comm`, are named from the text by Mathlib's rules, and kept only if another file uses the name: 4,421 of 15,341 at Mathlib `e97ceade1435` (pull request 20).

Extraction from elaborated environments (§4.3, ADR 0002, ADR 0004 decision 3) stays the way to close the gap, and is deferred, not dropped.

### 4. Kept current, and published for each user to run

- **Check.** A scheduled GitHub Actions workflow, [rebuild.yml](../../.github/workflows/rebuild.yml), reads each source's tracked ref every six hours, and on demand. GitHub may start a scheduled run late.
- **Rebuild.** When a ref moves, it reads that source's declarations again. It embeds only texts it has not embedded before, keyed by the SHA-256 of the text and the model, and reuses the rest. The store is kept in the Actions cache between runs.
- **Switch.** It writes the new index beside the old one, checks it, and switches to it in one step. The last good index is kept, to switch back to.
- **Publish.** A run on the default branch that makes a new index publishes it as a GitHub release of this repository, tagged `index-NAME`. A separate job does this: its token is the only one that can write, and it runs no PhysRAG code. It keeps the 7 newest releases and every one less than 30 days old, the retention §8.3 proposes. It runs only while a maintainer has set the repository variable `PUBLISH_INDEX` to `true` (pull request 28).
- **Use.** Each user runs `physrag dense download`, which checks every file against the release's manifest, then runs `physrag lookup`, `mcp` or `serve` on their own machine. There is no hosted service.

### 5. Interfaces

The command line, MCP over standard input and output, and HTTP on the user's own machine, returning the same results. The HTTP server has no sign-in, rate limits or TLS, so it listens on 127.0.0.1 unless told otherwise. The REST API of §7.1, with authentication and rate limits, and the Python client are deferred.

### 6. What is kept, deferred and dropped

**Kept,** as automated tests rather than a release-gate program:
- exact-name lookup returns the declaration, from every library that has it (from Q02);
- every result names its library, commit, path and line, and points at a real declaration (from Q03);
- results stay within their size limits (from Q09);
- an updated index matches a clean rebuild at the same commits (from Q10);
- an interrupted update leaves the last good index in place (from Q11);
- the security controls of §9.1 and the threat model (from Q12).

**Kept, to judge changes to the ranking:**
- a known-answer set of 70 queries, written by one author, an agent, each answer checked against its Lean source;
- 1,756 query-set queries built from Mathlib's theorem lists and Physlib's API maps, whose answers others chose. Their rules are proposed, for a maintainer to freeze;
- in both, a fixed half held out from tuning, chosen by the SHA-256 of each query's ID. A change is judged on the held-out totals.

**Deferred:**
- extraction from elaborated environments, and inventory reconciliation (D02, Q01);
- structural and type search, dependency-graph expansion and duplicate checks (§6.2);
- the `proof` and `duplicate_check` modes, and ADR 0004's goal slot (§6.3);
- API maps as a retrieval path, the Python client and the REST API (§7.1);
- signed snapshots (§8.3, threat model T15).

**Dropped:**
- the evaluation program of §10.1: its 1,200 held-out queries, historical tasks, pooled judgements and external reuse labels;
- the baseline and ablation comparisons of §10.2, and gates Q05 to Q08, Q13 and Q14 (§10.3);
- the agent experiments of §10.4;
- the production targets of §10.6: load, soak, availability and recovery objectives;
- D12, the Arena and Frontier integration.

## Options considered

- **Stop at the first library with a hit.** Not chosen by the maintainer: it needs a score cutoff, and a cutoff needs example questions with known answers. The known-answer set was built to compare rankings, not to set one.
- **Keep the specification and drop only the external reuse labelling.** Not chosen: the rest of §10 needs far more human judgement than the labelling did.
- **A lookup over fixed snapshots, updated by hand.** Not chosen: the maintainer wants the libraries followed automatically.
- **Extract from elaborated environments before the lookup ships.** Not chosen for now: it needs isolated build workers and Lean builds of every library before anything can be looked up. It stays the way to close the gap of decision 3.
- **A hosted lookup service.** Not chosen: it needs a host to pay for and run, and the maintainer wants no paid hosting.
- **The rebuild's Actions artifact as the way to share the index.** Not chosen: the workflow keeps it for 3 days, and downloading one needs a GitHub sign-in.
- **GitHub release assets.** Chosen by the maintainer: free for a public repository, downloadable without a sign-in, each file up to 2 GiB. An index of Physlib and Mathlib built on 8 December 2026 is 546 MB.

## Consequences

- **The specification is narrowed.** §14 points here. The sections this record drops or defers stay in the text for reference, but do not bind while this record stands.
- **Publishing waited for this record.** [docs/adr/README.md](README.md) lets nothing irreversible, such as a published snapshot, depend on an ADR before it is accepted. The maintainer accepted it on 29 December 2026 and set `PUBLISH_INDEX`.
- **Releases add up.** With a new index up to four times a day, and every release of the last 30 days kept, the releases can reach about 120, some 65 GB at 8 December's size. The retention is §8.3's, for the maintainer to change.
- **Published indexes carry the sources' text.** `texts.bin` and `records.json` hold declaration text from Physlib and Mathlib, both Apache-2.0. Each release's notes name every source's repository, commit and licence (§9.3). Whether that attribution is enough is for the maintainer to judge.
- **A release is checksummed, not signed.** A download shows that the files match the manifest and were served from the repository's releases, not who made them (threat model T15, T25).
- **Benchmarks.** `physrag benchmark` and its rules, labels and baseline A stay in the repository, unused by the plan. External reuse labelling stops, and [benchmarks/README.md](../../benchmarks/README.md) says so.
- **ADR 0003.** Its benchmark measures lexical quality on the development split, which no longer exists, and a lexical score has not helped so far (decision 2). Exact search of the vectors serves the lookup. If a lexical engine is needed, it will be chosen in a superseding record, on latency, size and recall against exact search; §6.1 would need amending, since it asks for an approximate index.
- **ADR 0004.** Only its text slot is in use, with an optional cross-encoder to reorder it. Its decision 6, choosing models on development-split results, gives way to decision 2 here.
- **Quality is measured, narrowly.** On the index the scheduled rebuild makes (Physlib `22985cd1281c`, Mathlib `e97ceade1435`, 278,391 declarations), measured on 8 December 2026 ([On the current index](../lookup.md#on-the-current-index)):

  | Queries | First | In the top 10 | Mean reciprocal rank |
  | --- | ---: | ---: | ---: |
  | Known answers (70) | 29 | 58 | 0.563 |
  | Known answers, re-ranked | 35 | 58 | 0.613 |
  | Query sets (1,756) | 695 | 1,203 | 0.491 |

  These figures describe these sets: one agent's 70 questions, and descriptions written by Mathlib's and Physlib's contributors. They tell whether a change helps; they do not measure the lookup on agents' questions in general.
- **Next work,** in order:
  1. **Recall.** For 553 of the 1,756 query-set queries, no answer is in the first 10 hits, and re-ranking cannot reach them. Another embedding model is the next thing to try; each model download needs the maintainer's approval.
  2. **Missing declarations,** through extraction from elaborated environments (decision 3).
  3. **Signed releases** (T15).
