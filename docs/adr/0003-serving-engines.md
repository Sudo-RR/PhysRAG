# ADR 0003: Serving engines for the snapshot bundle

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §6.1, §6.2, §8.3, §9.1, §10.6, §14

## Context

[SPECIFICATION §6.1](../../SPECIFICATION.md#61-deployment-architecture) serves search from the immutable snapshot bundle. That bundle holds:
- one embedded lexical engine, with a specified, versioned tokenizer and BM25 scoring;
- one memory-mappable approximate-nearest-neighbour vector index;
- read-only metadata and graph tables.

Every deployment loads the same bundle with the same engines and ranking code. There is no second serving path. §14 leaves the lexical engine and the vector index open.

Choosing well needs measurements on the real corpus, which Stage 2 produces. There is nothing to measure yet. So this record does not pick engines. It fixes:
- the hard requirements;
- the candidates;
- the benchmark that will decide;
- the decision rule.

Then the choice is mechanical when the corpus exists, and nobody tunes the test after seeing the results.

## Decision

**Choose the engines by the benchmark below, run on the Stage 2 corpus. Record the result in a new ADR that supersedes this one.** Until then, no code depends on a particular engine. The maintainer accepted this decision on 4 December 2026, in pull request 4: the requirements, candidates, benchmark and decision rule are fixed. The engines themselves are chosen later, by the benchmark.

### Hard requirements

A candidate that fails any of these is out:

1. **Licence.** Permissive and compatible with distributing PhysRAG under Apache-2.0.
2. **Platforms.** Maintained wheels for CPython 3.12 on Linux, macOS and Windows, x86-64 and arm64. Offline local serving runs on all three ([ADR 0001](0001-primary-stack.md)).
3. **Read-only use of immutable files.**
   - Opening and querying must never write to the bundle, so its checksums stay valid (§8.3).
   - It must memory-map, or otherwise avoid loading the whole index into RAM.
4. **Deterministic builds.** Building twice from the same records gives byte-identical files, or the engine documents a canonical checksum that is.
5. **Safe loading.** No pickle or other unsafe deserialization (§9.1), and no network access.
6. **Lexical only: PhysRAG controls the tokenizer.**
   - One versioned PhysRAG tokenizer is used at both index and query time. It splits namespace components and camelCase or snake_case terms, and keeps Unicode mathematical symbols (§6.2).
   - Ranking is BM25 with documented parameters.
7. **Vector only: exact search as a reference.** The candidate, or a plain scan of the same vectors, can return exact nearest neighbours, so recall can be measured.

### Candidates

| ID | Engine | Licence | Notes |
| --- | --- | --- | --- |
| L1 | SQLite FTS5 through Python's built-in `sqlite3` | Public domain | See below. |
| L2 | SQLite FTS5 with a Python tokenizer registered through [APSW](https://rogerbinns.github.io/apsw/textsearch.html) | Permissive (APSW) | Same file as L1; the tokenizer runs inside SQLite. FTS5 tokenizer support arrived in APSW 3.47.0.0. |
| L3 | [Tantivy](https://github.com/quickwit-oss/tantivy) through [tantivy-py](https://github.com/quickwit-oss/tantivy-py) | MIT | A directory of segment files. Before benchmarking, confirm that tantivy-py can take PhysRAG's tokens unchanged and that it scores with BM25. |
| V1 | [FAISS](https://pypi.org/project/faiss-cpu/) (`faiss-cpu`) | MIT | Wheels for Linux, macOS and Windows on x86-64 and arm64 (version 1.16.0). Memory-mapped loading depends on the index type; confirm for the types tested. |
| V2 | [USearch](https://github.com/unum-cloud/usearch) | Apache-2.0 | A read-only `view` maps the file. Its scan mode searches exactly. Wheels for Linux, macOS and Windows. |
| V3 | [sqlite-vec](https://github.com/asg017/sqlite-vec) | Apache-2.0 or MIT | Would live in the same SQLite file. It is pre-1.0 and warns of breaking changes, so it is a fallback only. |
| V0 | Exact scan of a memory-mapped matrix (NumPy) | BSD-3-Clause | The recall reference for every vector candidate. If it meets the latency targets at twice the corpus size, consider it as the engine: it is exact, simple and deterministic. |

More on L1, SQLite FTS5 ([docs](https://www.sqlite.org/fts5.html)):
- It has a built-in `bm25()` ranking function.
- Text is pre-tokenized by PhysRAG's Python tokenizer and stored so that FTS5 only splits on spaces.
- The whole bundle (lexical index, metadata and graph tables) could be a single file.
- To check: the exact tokenizer configuration.

Choosing V0 would need §6.1 amended, because it says "approximate". That is the maintainers' call, and it is the reason V0 is listed separately.

### The benchmark

Run on the Stage 2 corpus, meaning all three sources in their real environments, and on a set twice its size (§10.6). Use the reference host, or a documented equivalent. Measure:

- **Lexical quality:** Recall@10 and nDCG@10 on the development split of the benchmark queries (pull request 6). Never use the test split for this.
- **Tokenizer fidelity:** a fixed table of cases (namespaces, camelCase, snake_case, Unicode symbols, mixed formal and natural language). Every candidate must return the same tokens as PhysRAG's tokenizer.
- **Vector recall:** Recall@10 against V0's exact results, for each index type and parameter setting tried.
- **Speed:** warm p50 and p95 query latency at 1 and 10 concurrent clients, and cold open time. These feed the §10.6 targets: exact lookup ≤ 100 ms, and hybrid top-10 ≤ 2 s.
- **Resources:** index size on disk, resident memory while serving, and build time.
- **Determinism:** build twice and compare the bytes.
- **Platforms:** open a bundle and run a fixed query set on Linux, macOS and Windows in CI. Results must be identical across platforms.

The maintainers set the recall and quality thresholds before the run, and record them in the superseding ADR. The thresholds must not be changed after the results are seen.

### Decision rule

1. Drop every candidate that fails a hard requirement or a threshold.
2. Of the rest, prefer the setup with the fewest separate engines and files, since one SQLite file beats a file plus a directory. Then prefer lower p95 latency at 10 clients. Then prefer the smaller index.
3. Write a superseding ADR with the raw results, so anyone can re-run it.

## Options considered

- **Choose now from published benchmarks.** Rejected. Published results use other corpora and other tokenizers. PhysRAG's queries mix Lean names, Unicode and prose, and §6.1 asks for the choice "by ADR and benchmark".
- **PostgreSQL full-text search or pgvector.** Ruled out by §6.1 (not BM25, and no immutable snapshot isolation).
- **A hosted search or vector service.** Ruled out. Offline local use must work without paid credentials (§11), and every deployment must run the same engines (§6.1).
- **Elasticsearch, OpenSearch or another server process.** Not embedded and not memory-mapped from the bundle, so the same bundle could not be served offline.

## Consequences

- **Engine-agnostic interfaces.** Stage 3 code reaches the engines through two small interfaces:
  - a lexical index that is built from records into files, opened read-only, and returns ranked IDs;
  - the same for a vector index.

  Only the benchmark harness has more than one implementation.
- **Only the winner ships.** After the decision, the losing implementations are deleted, so the serving code keeps one path (§6.1).
- **The tokenizer is a contract.** It gets a version number, and changing it invalidates the lexical index of every snapshot built with it (§8.2).
- **Version changes are re-checked.** The chosen engines are pinned in `uv.lock`. Any version upgrade re-runs the determinism and platform checks.
