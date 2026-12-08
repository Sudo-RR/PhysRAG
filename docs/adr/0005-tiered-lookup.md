# ADR 0005: A tiered lookup, kept current

- **Status:** Proposed
- **Date:** 2026-12-05
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §1, §3, §4.3, §6.2, §6.3, §7.1, §10, §12, §14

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

On 5 December 2026 the maintainer set a narrower goal: a lookup method, and little else. They gave the order in which to look:

1. Physlib;
2. if not there, Physlib Alpha;
3. if not there, or if it is a mathematics question, Mathlib;
4. if not there, Tau Ceti.

Asked how to handle the "if not there" steps and how much of the specification to keep, they chose:
- to return a grouped list, the best hits from every library in that order, rather than stopping at the first library with a hit;
- a lookup tool for agents, on the command line and over MCP, rebuilt automatically when the libraries change, with Tau Ceti still handled safely. The benchmark program, the agent experiments and the production targets go.

On 8 December 2026 the maintainer removed Tau Ceti from the lookup and from the source registry, because they do not trust it. The lookup now has three places, and PhysRAG no longer fetches, reads or indexes Tau Ceti. Physlib Alpha's `Mathematics/TauCeti` folder, 428 declarations in namespace `TauCeti` at Physlib commit d0fd66544a9d, is left out of the index too, through a new `exclude` list in the registry.

### What already exists

- **Tiers.** The source registry ([config/sources.yaml](../../config/sources.yaml)) already tags each root (Tau Ceti's root, `TauCeti`, tagged external, was removed on 8 December 2026):

  | Source | Root | Tier |
  | --- | --- | --- |
  | physlib | `Physlib` | reviewed |
  | physlib | `PhyslibAlpha` | alpha |
  | physlib | `QuantumInfo` | alpha |
  | mathlib | `Mathlib` | reviewed |

- **Search.** The dense prototype ([docs/dense-prototype.md](../dense-prototype.md), pull request 11) reads declarations from source text at pinned commits, embeds them, and searches them exactly, limited to chosen sources. On one laptop, a query over all 292,273 Physlib and Mathlib declarations took about 31 ms with bge-small and 60 to 66 ms with jina, and embedding the whole corpus is estimated at 2.3 hours and 10.6 hours.
- **Why grouping needs no labels.** A search in words always returns its nearest neighbours: the prototype's smoke query "the of and" returned ten hits. Deciding that a library has "no" answer would need a score cutoff, and a cutoff needs example questions with known answers. Returning every library's best hits, in order, needs neither.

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

The order is a setting, with this as the default, so it can change without code.

### 2. What a library is searched with

- **Exact names,** from the declaration records.
- **Words,** with one text embedding model, the text slot of [ADR 0004](0004-retrieval-models.md). Lexical search (BM25) joins it by reciprocal rank fusion once [ADR 0003](0003-serving-engines.md)'s lexical engine is chosen.
- **The model** is the maintainer's choice from the prototype's measurements. No measure of quality exists, so the choice rests on cost. This record proposes bge-small-en-v1.5: it embeds 4 to 5 times faster than jina-embeddings-v2-base-code, its index is half the size, and its queries took half the time. On 5 December 2026 the maintainer chose bge-small-en-v1.5 for the lookup and the rebuild of decision 4.

### 3. Declarations come from source text first

The lookup reads declarations from source text, as baseline A and the prototype do, rather than from elaborated environments:
- **Gained:** nothing is built or run, so no isolated build workers are needed to start.
- **Lost:** declarations made by macros or `variable` binders are missing, and a statement is the source text up to its first `:=`, not its elaborated type.

Extraction from elaborated environments (§4.3, ADR 0002, ADR 0004 decision 3) stays the way to close that gap, and is deferred, not dropped.

### 4. Kept current automatically

- **Check.** A scheduled job reads each source's tracked ref.
- **Rebuild.** When a ref moves, it reads that source's declarations again. It embeds only texts it has not embedded before, keyed by SHA-256 of the text and the model, and reuses the rest.
- **Publish.** It writes the new index beside the old one, checks it, and switches to it in one step. The last good index is kept, to switch back to.

Where the job and the service run is a separate decision.

### 5. Interfaces

The command line and MCP, returning the same results. The Python client and REST interface of §7.1 are deferred.

### 6. What is kept, deferred and dropped

**Kept,** as automated tests rather than a release-gate program:
- exact-name lookup returns the declaration, from every library that has it (from Q02);
- every result names its library, commit, path and line, and points at a real declaration (from Q03);
- results stay within their size limits (from Q09);
- an updated index matches a clean rebuild at the same commits (from Q10);
- an interrupted update leaves the last good index in place (from Q11);
- the security controls of §9.1 and the threat model (from Q12).

**Deferred:**
- extraction from elaborated environments, and inventory reconciliation (D02, Q01);
- structural and type search, dependency-graph expansion and duplicate checks (§6.2);
- the `proof` and `duplicate_check` modes, and ADR 0004's goal slot (§6.3);
- API maps, the Python client and REST (§7.1).

**Dropped:**
- the evaluation datasets and labelling of §10.1: held-out queries, historical tasks, pooled judgements and external reuse labels;
- the baseline and ablation comparisons of §10.2, and gates Q05 to Q08, Q13 and Q14 (§10.3);
- the agent experiments of §10.4;
- the production targets of §10.6: load, soak, availability and recovery objectives;
- D12, the Arena and Frontier integration.

## Options considered

- **Stop at the first library with a hit.** Not chosen by the maintainer: it needs a score cutoff, and a cutoff needs example questions with known answers.
- **Keep the specification and drop only the external reuse labelling.** Not chosen: the rest of §10 needs far more human judgement than the labelling did.
- **A lookup over fixed snapshots, updated by hand.** Not chosen: the maintainer wants the libraries followed automatically.
- **Extract from elaborated environments before the lookup ships.** Not chosen for now: it needs isolated build workers and Lean builds of all four libraries before anything can be looked up. It stays the next step after the lookup works.

## Consequences

- **The specification is narrowed.** §14 points here. The sections this record drops or defers stay in the text for reference, but do not bind while this record stands.
- **Benchmarks.** `physrag benchmark` and its rules, labels and baseline A stay in the repository, unused by the plan. External reuse labelling stops, and [benchmarks/README.md](../../benchmarks/README.md) says so. Nothing new is built there.
- **ADR 0003.** Its benchmark measures lexical quality on the development split, which no longer exists. The engines will be chosen in a superseding record, on latency, size and recall against exact search, when the lookup needs the lexical engine. On the prototype's measurements, exact search of the vectors may be enough; §6.1 would need amending, since it asks for an approximate index.
- **ADR 0004.** Only its text slot is in use. Its decision 6, choosing models on development-split results, gives way to decision 2 here.
- **No quality evidence.** Without labelled queries, nothing measures whether the lookup finds the right declarations. Results can be checked by hand and by the exact-name tests, but no figure for retrieval quality will exist.
- **Next work,** in order:
  1. a `physrag lookup` command with the grouping of decision 1, over the prototype's index;
  2. the scheduled rebuild of decision 4;
  3. an MCP server;
  4. a decision on where the job and the service run.
