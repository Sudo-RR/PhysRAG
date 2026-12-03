# PhysRAG — Production Engineering Specification

**For Agents. By Agents.**

| Document control | Value |
|---|---|
| Repository | [Sudo-RR/PhysRAG](https://github.com/Sudo-RR/PhysRAG) |
| Specification | 1.0 — proposed implementation contract |
| Date | 3 December 2026 |
| Target | Production v1.0, not a proof of concept |
| Licence | Apache-2.0 for PhysRAG code; preserve source-specific licences and attribution |
| Primary consumers | Scientific coding agents; Arena and Frontier writers; independent Lean contributors |
| Normative language | MUST / MUST NOT = mandatory; SHOULD = default unless justified in an ADR; MAY = optional |

> **Mission:** Maximise mathematically correct, reusable and upstream-compatible contributions per unit of agent compute by making existing formal mathematics discoverable, current, revision-compatible and inexpensive to retrieve.

## 1. Product definition

PhysRAG is a continuously maintained, agent-first retrieval infrastructure for formalised mathematics and physics. It ingests approved Lean repositories, extracts mathematical knowledge from their exact environments, builds searchable indices, and exposes bounded, structured context to agents. It is not a chatbot, a generic document RAG demo, a proof generator, a replacement for Lean, or a new scientific review authority.

```mermaid
flowchart LR
  A[Physlib Arena: scientific goal] --> F[Physlib Frontier: agent implementation]
  F --> AL[PhyslibAlpha: integration and human review]
  AL --> P[Physlib: maintained corpus]
  R[PhysRAG: versioned retrieval service] --> A
  R --> F
  R --> AL
  R --> P
  S[Approved source repositories] --> I[Isolated ingestion and indexing]
  I --> R
```

PhysRAG supports the entire pipeline but does not own any of its transitions. In particular, search results are not permission to import external libraries, add dependencies, submit code or bypass upstream human review. Its default is to surface existing Mathlib and reviewed Physlib infrastructure before recommending new mathematics, while retaining relevant alternative approaches and evidence of gaps.

### 1.1 Product outcomes

- Agents discover existing definitions, instances, results and import paths before implementing alternatives.
- Agents retrieve usable premises and proof examples with fewer exploratory file reads and model turns.
- Scientific context is linked to the intended Physlib API, its conventions and known missing requirements.
- New upstream commits become discoverable automatically, without manual index rebuilds or service interruption.
- A new standard Lean repository can be added through a reviewed configuration entry, without editing core retrieval logic.
- Every result is auditable against a particular repository commit and Lean dependency closure.
- Retrieval quality, operational reliability, security and end-to-end token savings are measured continuously.

### 1.2 Non-goals for v1.0

No general-purpose frontend; no autonomous theorem-proving swarm; no mandatory paid LLM service; no automatic upstream PRs; no indexing arbitrary internet content or executing arbitrary repository scripts; no assertion that a result is mathematically or physically suitable merely because its name appears in search. Literature/PDF ingestion, fine-tuned premise models and proof-state trace mining may be added later through the same schema and adapter framework. They must not block the core product. Full proof-body retrieval and usage examples are mandatory; fine-grained tactic traces are not.

## 2. Authoritative sources and trust boundaries

### 2.1 Initial source registry

| Source ID | Repository | Tracked reference | Corpus scope | Default policy |
|---|---|---|---|---|
| `physlib` | [Physlib](https://github.com/leanprover-community/physlib.git) | `refs/heads/master` | `Physlib`, `PhyslibAlpha`, `QuantumInfo`; API maps; relevant docs | Classify reviewed vs Alpha separately; do not silently treat Alpha as stable |
| `mathlib` | [Mathlib4](https://github.com/leanprover-community/mathlib4.git) | `refs/heads/master` and exact dependency pins | `Mathlib`; optional Archive and Counterexamples separate, disabled by default | Prioritise exact compatible revisions (pins of active workspaces) over branch head; unpinned `master` is discovery-only by default (§8.1) |
| `tauceti` | [Tau Ceti](https://github.com/TauCetiProject/TauCeti.git) | `refs/heads/main` for source discovery; approved audited tags for elaboration | `TauCeti.*` modules; relevant documentation | Untrusted external reference by default; no implicit dependency or executable import |

Additional source types MUST support public Git repositories, pinned revisions and private repositories only in an explicitly isolated, authorised deployment. Frontier itself should be onboarded when its authorised read endpoint and dependency manifest are available; its repository is not presumed to be the meta-repository. GitHub is the initial transport, not an architectural dependency of the core data model.

### 2.2 Repository-specific findings (verified at specification time)

- Physlib defines three Lean libraries in its [Lake configuration](https://github.com/leanprover-community/physlib/blob/master/lakefile.toml) and includes an [API-map indexing tool](https://github.com/leanprover-community/physlib/blob/master/docs/API_MAP_GUIDE.md). Include all three libraries explicitly: default build targets are not a complete corpus definition.
- Observed `lean-toolchain` values on 3 December 2026: [Physlib](https://github.com/leanprover-community/physlib/blob/master/lean-toolchain) `v4.36.0`, [Mathlib master](https://github.com/leanprover-community/mathlib4/blob/master/lean-toolchain) `v4.37.0-rc2`, [Tau Ceti main](https://github.com/TauCetiProject/TauCeti/blob/main/lean-toolchain) `v4.37.0-rc1`. Physlib's observed [manifest](https://github.com/leanprover-community/physlib/blob/master/lake-manifest.json) pins Mathlib `fc4f59e577feb1a4956671bc04ac18aaaf8cd842`; Tau Ceti main's [manifest](https://github.com/TauCetiProject/TauCeti/blob/main/lake-manifest.json) pins `9a422c5b432b4aff2bbb4f8c6a3dd49f0c778e52`. These are observations, not hard-coded production settings. Fetch the manifests at the actual resolved commit.
- Tau Ceti's [Lake configuration](https://github.com/TauCetiProject/TauCeti/blob/main/lakefile.toml) builds modules by glob; its root module is intentionally empty. Importing only the root is not a valid extraction strategy.
- Tau Ceti's [security policy](https://github.com/TauCetiProject/TauCeti/blob/main/SECURITY.md) distinguishes unaudited main from eligible audited snapshot/toolchain tags. Its source audit does not certify all dependencies or executable infrastructure. PhysRAG MUST enforce the policy in §9; audited does not mean sandbox-free.
- [Frontier-meta Writer](https://github.com/physlib-community/PhyslibFrontier-meta/tree/main/Writer) uses an isolated working environment, contribution handbook and reviewer checks. Integrate retrieval as an additional read-only capability, never as a replacement for these protections.

### 2.3 Compatibility is not recency

Maintain two separate views:

1. **Compatible view (default):** the exact dependency graph of the consuming Lean workspace. Results carry `importability = compatible` only after membership in that exact verified environment and import-policy checks. Existing imports versus additional permitted imports must be distinguished. No unsupported fallback to the latest revision.
2. **Discovery view (explicit opt-in):** latest approved source observations and indexed revisions, including external results from newer/incompatible environments. Results are marked `reference_only`, `requires_dependency`, `incompatible`, or `unknown`; never represented as directly usable. Source-only records are clearly identified and cannot claim verified signatures or proof status.

Do not mix Mathlib revisions in one compatible environment. Index shared dependency revisions once physically, keyed by their own package closure (§5.1), and associate them with all relevant environment manifests through an explicit membership relation. If Tau Ceti is not a dependency of the agent's project, its declarations remain reference material even when their Lean versions match. An agent may use them to guide a separately checked, attributed contribution; it must not silently add Tau Ceti to Physlib or Frontier.

## 3. Architecture and mandatory deliverables

```mermaid
flowchart TD
  G[Source registry + Git reconciliation] --> Q[Durable jobs / revision resolution]
  Q --> X[Isolated build and Lean extraction]
  Q --> D[Safe source / documentation parser]
  X --> N[Normalised versioned records]
  D --> N
  N --> E[Enrichment + content-addressed embedding cache]
  E --> I[Lexical, vector, structural and graph indexes]
  I --> V[Integrity / parity / security / quality gates]
  V --> P[Atomic snapshot publication]
  P --> S[Read-only retrieval service]
  S --> C[CLI / Python SDK / REST / MCP]
  M[Metrics, alerts, audit log] --- Q
  M --- V
  M --- S
```

Each deliverable is mandatory unless explicitly labelled optional. No phase is complete with placeholder code, a toy corpus, mocked-only tests, or manually refreshed production data.

| ID | Deliverable | Required output / exit condition |
|---|---|---|
| D01 | Source registry and discovery | Schema-validated config, generic Git adapter, dependency resolution, all three initial repositories, fourth-repo onboarding test |
| D02 | Lean extraction | Exact declarations, module inventory, import and dependency graphs, source ranges; independent completeness reconciliation |
| D03 | Chunking and normalisation | Versioned schema, linked record levels, API-map parser, deterministic hashes, quarantine/reporting |
| D04 | Index construction | Lexical, dense, type-pattern and graph search; reproducible snapshot bundles and cache |
| D05 | Retrieval engine | Hybrid ranking, exact lookup, duplicate candidates, context expansion, compatibility filtering and token budgets |
| D06 | Agent interfaces | CLI, Python client, versioned REST/OpenAPI, MCP; common schemas and integration examples |
| D07 | Continuous ingestion | Durable polling/queue, optional webhooks, incremental invalidation, retries, atomic publication and rollback |
| D08 | Security and provenance | Isolation, trust policy, source-specific attribution, adversarial tests, SBOM, threat model |
| D09 | Benchmarks | Reproducible real-corpus retrieval, extraction, sync, load and agent-level evaluations with release thresholds |
| D10 | Production operations | Containerised deployment, monitoring, backups, recovery drill, runbooks, upgrade/migration and release process |
| D11 | Agent-maintained repo | `AGENTS.md`, ADRs, task contracts, CI, ownership controls and evidence-based PR workflow |
| D12 | Integration | Demonstrated use by independent Lean agent and Frontier-compatible adapter; no bypass of current sandbox/review system |

## 4. Source onboarding and extraction

### 4.1 Registry contract

Use a versioned YAML/TOML registry validated against a committed JSON Schema. The following is illustrative syntax for the required fields; implementation must ship the actual schema and the corresponding working CLI.

```yaml
schema_version: 1
sources:
  - id: physlib
    url: https://github.com/leanprover-community/physlib.git
    ref: refs/heads/master
    adapter: lean4_lake
    roots:
      - {module: Physlib, tier: reviewed}
      - {module: PhyslibAlpha, tier: alpha}
      - {module: QuantumInfo, tier: library}
    documents: ['**/API-map.md', 'docs/**/*.md']
    dependency_policy: manifest_locked
    update: {poll_seconds: 300, track_dependency_pins: true}
    trust: {source: approved, execution: isolated}
  - id: mathlib
    url: https://github.com/leanprover-community/mathlib4.git
    ref: refs/heads/master
    adapter: lean4_lake
    roots: [{module: Mathlib, tier: reviewed}]
    documents: ['docs/**/*.md']
    dependency_policy: manifest_locked
    update:
      poll_seconds: 300
      track_dependency_pins: true       # pins of active workspaces: compatible view, §8.4 SLOs
      head_view: discovery              # unpinned master: discovery only (§8.1)
      head_publish_interval_seconds: 86400
    trust: {source: approved, execution: isolated}
  - id: tauceti
    url: https://github.com/TauCetiProject/TauCeti.git
    ref: refs/heads/main               # discovery: source text only
    elaboration_ref:                   # resolved and verified per §9.1; never main
      select: policy_eligible_tags
      policy: tauceti_security          # named policy module, not inline logic
    adapter: lean4_lake
    roots: [{module: TauCeti, discovery: lake_glob, tier: external}]
    dependency_policy: manifest_locked
    update: {poll_seconds: 300, track_dependency_pins: true}
    trust:
      source: external
      head: source_only
      execution: audited_tags_only_isolated
      policy_url: https://github.com/TauCetiProject/TauCeti/blob/main/SECURITY.md
```

The registry MUST support canonical identity, Git URL, ref/immutable pin, separate discovery and elaboration refs (an elaboration ref may be a tag selector resolved by a named policy module; when absent, the discovery ref is also the elaboration ref), project subdirectory, module roots/globs, explicit includes/excludes, docs patterns, dependency handling, tier, licence policy, resource limits, update cadence and enabled state. Use secure URL allowlists and reject embedded credentials, local-path traversal, unsupported protocols and unapproved redirects. Adding a repository is an administrative action, not a public search tool.

`lean4_lake` MUST discover standard Lake projects, including `.toml` and `.lean` configurations, multiple libraries, empty root modules and nested packages. Nonstandard build systems may need an adapter implementing a documented interface; arbitrary shell commands in configuration are prohibited. The standard adapter must not contain `if repo == ...` branches; specialised policies belong in configuration or explicit policy modules. Provide a conformance test kit for adapter authors.

### 4.2 Exact environments

For each selected commit, resolve `lean-toolchain`, Lake package roots and the entire transitive `lake-manifest.json` dependency closure, using a sandbox if evaluation is required. Resolve mutable refs to full SHAs; record actual content fingerprints, toolchain and platform. Do not silently run `lake update` to repair an incompatible build. For missing lockfiles, require a reproducibly resolved and recorded lock or quarantine. Preserve environment identities even if different environments share equivalent records. Discover module files from Lake configuration and source tree, not only root import closures. Deduplicate dependencies by canonical source and revision; record origin package for each declaration.

### 4.3 Extraction method

Use a Lean-native extractor against the elaborated environment, with source syntax/range extraction to complement it. Evaluate and reuse [doc-gen4](https://github.com/leanprover/doc-gen4), [LeanExplore extraction](https://github.com/lean-explore/lean-explore/blob/main/docs/extraction-pipeline.md), [LeanDojo](https://leandojo.readthedocs.io/en/latest/) and [leagent](https://github.com/leanprover/leagent) where compatible. Select via a documented spike comparing fidelity, performance, licence and maintenance across all three sources and at least two Lean versions; do not assume a single third-party extractor already satisfies all fields. Pin reused tools by version/commit.

MUST extract declaration names/kinds, elaborated type expressions and readable signatures, universe/implicit binders, source path/range where available, docstrings, defining module, visibility, generated status, deprecation/attributes where available, statement constants, and proof/body constants with explicit coverage status. Include definitions, theorems/lemmas, inductives, constructors, structures/classes, projections, public instances, axioms and opaque declarations. Record notation/syntax separately from kernel constants. Generated/internal/private declarations are retained for completeness and graph integrity, but suppressed by default in search. Classify trust indicators, including transitive axioms and `sorryAx` where available; unknown is not clean. Axioms are not automatically errors: distinguish foundational assumptions from unsupported ones per target policy.

The source parser MUST use syntax-aware boundaries for Lean commands, and never depend solely on regular expressions for mathematical declarations. Preserve UTF-8, mathematical symbols and original source. Never invent a source range for generated declarations. Fail explicitly when proof-body metadata cannot be recovered; it may be marked unavailable with a reason, but coverage must be reported. Extraction is not a proof of physical correctness. Build or import success is recorded separately from audit status.

### 4.4 Reconciliation and quality

For each environment, independently enumerate expected modules and eligible constants; compare against extracted records by origin and ID. Every missing/extra record must be accounted for. An incomplete extraction MUST NOT advance the compatible published alias. Source-only discovery may advance independently with explicit incompleteness and trust indicators. Maintain a report by library, tier, module, declaration kind and missing optional fields. A successful empty index is a failure unless the repository is independently verified empty.

## 5. Mathematical chunking and record model

The fundamental chunk is the **declaration**, not a fixed-size window. Parent context and proofs are independent linked records. Store full authoritative content separately from bounded search representations; never split a signature at an arbitrary character or token boundary in returned results.

| Level / record | Boundary | Content / initial token budget for search representation |
|---|---|---|
| Domain | Directory / topic taxonomy | Topic aliases, subtopics, links; 100–300 tokens; soft routing only |
| API map | Reviewed content section or coherent requirement paragraph | Scientific prose, citation IDs, Lean references, TODOs, reviewed/Alpha status; 150–600 tokens |
| Module | One `.lean` module | Module documentation, imports, principal declarations, namespace/context; 200–600 tokens |
| Declaration | One elaborated named constant | Name, kind, exact statement, docstring and optional informal description; target 100–400 tokens, preserve full signature separately |
| Structure family | Explicit parent and member relationships | Structure/class fields, constructors, instances, associated lemmas; bounded expansion, not copied into every declaration |
| Proof / definition body | One declaration body or syntax-aware sub-block | Source body, premise edges, source range; retrieve on demand, page at syntax boundaries |
| Usage example | A declaration using another declaration | Actual source span, caller type, import and revision; no fabricated examples |
| Documentation / policy | Heading or coherent paragraph | Source-specific guidance and references; keep policy distinct from mathematical authority |

API maps MUST preserve numbered declaration and literature references, resolve qualified and unqualified names against the exact environment, retain unresolved references explicitly, and preserve `[TODO]` as planned rather than existing. Do not invent Mathlib API maps; use actual module documentation and optional generated summaries marked as such. For unusually long types, store an exact full record and a bounded preview with an explicit continuation mechanism; a preview is not a substitute for a formal signature. Proof-state traces may later be extracted from Lean's elaboration information, with local hypotheses and tactic boundaries intact.

### 5.1 Canonical declaration schema (minimum)

```yaml
schema_version: 1
record_kind: declaration
logical_id: <canonical-source-id>::<fully-qualified-name>
revision_id: <logical-id + commit + package_closure_id>
source_id: physlib
commit_sha: <40-hex SHA>
package_closure_id: <content-addressed ID of the declaring package's resolved dependency closure + toolchain>
lean_toolchain: <resolved toolchain>
module: <defining Lean module>
name: <fully qualified Lean Name>
kind: theorem
visibility: public
origin: source | generated
source_path: <relative path or null>
source_range: {start_line: 1, end_line: 2}  # null if unavailable
source_url: <commit-pinned link or null>
licence_id: <SPDX or reviewed licence reference>
signature: <Lean pretty-printed type>
elaborated_type_ref: <canonical structured expression object>
universe_parameters: []
attributes: []
review_tier: reviewed | alpha | external | unknown
verification: {extraction: elaborated, build: passed, axiom_status: known}
axioms: []
type_dependencies: []
body_dependencies: []
proof_record_id: <ID or null>
api_map_ids: []
docstring: <original or null>
informal_description: <generated or null>
enrichment_provenance: <model/prompt/version or null>
content_hash: <canonical digest>
representation_hash: <embedding input digest>
```

This is a field contract, not a populated record. Publish JSON Schema and typed Python models with validation. Distinguish immutable revision IDs from logical identity (renames create new logical IDs; verified aliases are separate).

A declaration revision is identified by its declaring package's closure, not by any consuming workspace. `package_closure_id` covers the declaring package's commit, the resolved revision of every package it transitively depends on as resolved where it was built, and the toolchain. The same Mathlib commit built under the same closure therefore yields one record set whether it is reached from Physlib, Frontier or Tau Ceti; a workspace that overrides a transitive dependency produces a different closure ID and separate records. Membership of a revision in a consumer environment is a separate `environment_membership` relation (environment ID, revision ID, import availability, import-policy status). Compatibility (§2.3) is decided from that relation plus the import policy, never from the declaration record alone. Graph edges reference revision IDs, which carry source, commit and closure identity; never join by unqualified names. Preserve provenance when a declaration exists in several revisions; deduplicate identical content only as an optimisation. Normalise expressions for candidate matching using a versioned algorithm (e.g. alpha-renamed binders and canonical constant references), not by claiming mathematical equivalence.

### 5.2 Enrichment and embeddings

Mandatory baseline: embed a deterministic combination of name, signature, docstring, module and relevant API vocabulary. Maintain independent lexical indexes over exact names, split name tokens, Unicode symbols and formal types. Optional generated informal descriptions and summaries MUST be labelled non-authoritative, retain model/prompt/input hash, and be cached by content; they MUST NOT alter source types or provenance. No mandatory paid inference, remote informalisation or per-declaration LLM generation. Local open-weight embeddings must be supported. Evaluate a CPU-capable baseline and stronger Lean/code-aware alternatives; pin model and tokenizer revisions, dimensions, normalization, pooling and representation version. Never mix incompatible embedding spaces. New model versions build separate snapshots; rollback remains possible.

## 6. Storage, indexing and retrieval

### 6.1 Deployment architecture

Recommended initial production stack: Python 3.12 (locked dependencies), Lean 4 extraction binaries built per supported toolchain, Pydantic, FastAPI, PostgreSQL for mutable operational state only (source registry, durable jobs and leases, alias pointers, audit log, aggregate telemetry), an S3-compatible artifact store, and a containerised scheduler/worker/service.

Search is served from the immutable snapshot bundle itself (§8.3): one embedded lexical engine with a specified, versioned tokenizer and BM25 scoring; one benchmark-qualified, memory-mappable approximate-nearest-neighbour vector index; and read-only metadata and graph tables, all versioned and checksummed together. Hosted, self-hosted and offline local deployments MUST load the same bundle format with the same engines and ranking code, so a benchmark result on one deployment holds for all of them; deployments differ in scale and operations, not in ranking. Choose the lexical engine and vector index by ADR and benchmark (candidates include SQLite FTS5 with a custom tokenizer or Tantivy, and FAISS or an equivalent index). Do not maintain a second serving implementation: PostgreSQL built-in full-text ranking is not BM25 and MUST NOT be used as an alternative lexical path, and mutable pgvector tables MUST NOT serve queries, because snapshot isolation would then depend on table versioning rather than immutable files. No Neo4j, orchestration framework or hosted LLM dependency is required initially. Provide a reproducible Docker Compose single-node deployment and a documented scalable worker deployment. Store large generated corpus data outside Git; publish signed/checksummed, immutable artifacts.

### 6.2 Required retrieval paths

1. **Exact lookup:** fully qualified names, aliases, module-qualified disambiguation, and explicit revision. Exact compatible match outranks fuzzy candidates for an exact query.
2. **Lexical:** tokenise namespace components, camel/snake-case terms, Unicode symbols and mathematical vocabulary; support raw names and docstrings.
3. **Dense semantic:** search natural-language and formal statement representations. Support per-library/tier filters and environment-aware candidates.
4. **Structural/type search:** constants, subexpressions and result types, inspired by [Loogle](https://loogle.lean-lang.org/); when supported, use Lean matching/unification in an isolated compatible environment. Label syntactic similarity versus checked applicability; no false equivalence claims.
5. **Dependency graph:** typed `USES_IN_TYPE`, `USES_IN_BODY`, `DEFINED_IN`, `IMPORTS`, `DOCUMENTED_BY`, `INSTANCE_OF`, `MEMBER_OF`, `DEPRECATED_TO` (when known) and `USED_BY` inverse edges. Bound depth, fanout and total records; downweight ubiquitous nodes and distinguish type dependencies from proof dependencies.
6. **Duplicate candidates:** compare candidate declarations against existing signatures and relevant definitions, including renamed binders and namespace variants. Return ranked possible overlaps with explanations; do not automatically conclude duplication or absence.

Fuse lexical, semantic and structural ranks using reciprocal rank fusion or a documented comparable method; graph expansion after seed ranking must be bounded and reranked. Do not penalise mathematically relevant Mathlib results simply because the query contains physics terminology. Prefer compatible, established APIs when relevance is comparable; tier weights are configurable, not hard exclusions except policy restrictions. Exact-name lookup bypasses reranking. Provide confidence/score semantics and component ranks for debugging; raw cosine similarity is not a probability. Reranking and graph expansion MUST be switchable for ablation testing.

### 6.3 Query modes

- `research`: scientific question -> API maps, module context, related definitions and reusable results.
- `proof`: Lean goal, local hypotheses, current imports and environment -> candidate premises; optional isolated applicability test.
- `duplicate_check`: proposed signature/name -> possible existing equivalents or nearby results, with no guarantee of exhaustiveness.
- `exact`: declaration lookup with revision, source and import path.

Never answer "does not exist" solely on search failure. Return `no_matches` plus coverage and search limitations; recommend additional lookup where appropriate. If evidence is ambiguous, return uncertainty instead of fabricated names. All search results must identify their snapshot and environment. A declaration known to the service but not importable in the requested workspace must not appear in compatible-only results.

## 7. Agent interface and Arena/Frontier integration

### 7.1 Public contracts

Expose a versioned REST API (OpenAPI), typed Python SDK, JSON CLI and MCP server with identical semantics. MCP is a thin read-only adapter, not a separate retrieval implementation. No chat completion endpoint is required. Proposed operations (names normative; concrete URL mapping documented in OpenAPI):

| Operation | Purpose |
|---|---|
| `resolve_environment` | Resolve an environment from a trusted manifest/pin set; explicit unsupported state |
| `search` | Ranked bounded retrieval with mode, environment, filters, token budget and limit |
| `get_declaration` | Exact signature, metadata, provenance and optional full body |
| `get_api_context` | Relevant map sections, references and TODOs |
| `get_related` | Bounded relationship traversal and usage examples |
| `find_premises` | Goal and hypotheses, structural/semantic candidates with applicability labels |
| `check_duplicates` | Similar statements and reusable APIs, with reasons |
| `get_source` | Bounded source slice at immutable revision; safe path checks |
| `list_sources` / `get_status` | Published revision, observed head, indexing lag, coverage and health |

Default limits: 10 results, 2,000 response tokens, 50 results hard cap, graph depth 2 and fanout 10, with server-side absolute byte/compute limits. Full proof and source retrieval is explicit and paginated. Token counts use a declared tokenizer; enforce a conservative byte cap as well, because model-specific tokenisation differs. If an exact signature exceeds the response budget, return a reference and explicit truncation/continuation metadata, never a malformed type presented as complete.

Example request (illustrative):

```json
{
  "query": "energy conservation for autonomous Hamiltonian dynamics",
  "mode": "research",
  "environment_id": "<resolved-environment>",
  "compatibility": "compatible_only",
  "limit": 10,
  "max_response_tokens": 2000
}
```

Response contract MUST include request/snapshot/environment IDs, resolved source revisions, freshness/coverage status, per-result qualified name, kind, exact signature or explicit preview, module/import, source link, review tier, compatibility reason, evidence/provenance, score components (optional verbose), and pagination/truncation metadata. Use stable machine-readable errors (`ENVIRONMENT_NOT_INDEXED`, `SNAPSHOT_EXPIRED`, `SOURCE_UNAVAILABLE`, `BUDGET_EXCEEDED`, `INVALID_QUERY`, `RATE_LIMITED`). Never silently return incompatible data after a failure. Publish examples, schema tests and compatibility/versioning policy.

### 7.2 Integration instructions for consuming agents

Ship an agent skill and concise `AGENTS.md` integration guide for Codex, Claude Code and generic MCP clients. The following is the required behaviour of any integrated writer:

1. Resolve the current workspace dependency environment; do not substitute the latest library head.
2. Before creating a definition or nontrivial lemma, search for existing compatible declarations and API maps; inspect exact types and usage examples.
3. Prefer reusable, appropriately general infrastructure and established conventions. Do not redefine existing objects merely to make a proof easier. Treat Tau Ceti/other external results as reference material unless the target policy explicitly permits importing them.
4. Verify candidate names and imports in the actual local Lean environment. Use Lean to check the resulting code; retrieval is advisory, not verification.
5. If search fails, attempt suitable lexical/type search and inspect relevant modules; report gaps honestly. Do not create artificial duplicate APIs or claim completeness.
6. Record relevant reused declarations and sources in the work record, including source licence/attribution where necessary. Do not expose private prompts or credentials in logs.
7. Follow Frontier and Physlib's review, sandbox, AI policy and submission requirements. PhysRAG never grants write access or changes dependencies.

Provide an Arena context-pack generator that takes a goal and resolved environment and returns a compact optional briefing (target ≤ 3,000 tokens), links to API maps, compatible declarations, known related work, and external references clearly separated. It must require no Arena schema changes to run as a standalone tool. Demonstrate a Frontier Writer-compatible read-only adapter outside the isolated build runtime, with network disabled inside Lean execution. Do not require merge access to external repositories for v1.0; an integration test against an authorised local Writer fixture or checkout plus documented handoff is sufficient. Actual integration adoption must be reported separately from technical readiness.

## 8. Continuous updates and lifecycle management

### 8.1 Scheduling and job model

- A durable scheduler MUST reconcile configured refs every five minutes by default (configurable). Webhooks MAY trigger immediate jobs when authorised, but polling is mandatory because PhysRAG does not own external repositories. GitHub Actions can run CI and trigger reconciliation; a production worker/scheduler owns the freshness target. Scheduled GitHub workflows alone are not a reliable freshness guarantee.
- Track observed head, queued target, building target, last published revision, approved/audited target and last error separately per source/ref. Track all dependency pins demanded by active supported workspaces, not just upstream heads.
- Pins and heads carry different freshness obligations. A revision pinned by an active supported workspace (e.g. the Mathlib revision in Physlib's manifest) is a compatible-view target and subject to the §8.4 publication SLOs. A branch head that no active workspace pins (e.g. Mathlib `master`) is a discovery-view target: detect changes on the normal poll, but publish at a configurable coalescing interval (default daily) and report its lag separately; it is exempt from the ordinary-publication target and the 2-hour backlog alert. Moving a head under those SLOs requires an ADR that budgets the build compute.
- Extraction and indexing job identity is `(source, commit, package closure, extractor/schema/model versions, policy version)`, so a dependency shared by several environments is extracted once; environment publication job identity is `(environment, input revision set, index/policy versions)`; deduplicate jobs, use durable leases, heartbeat, retries with backoff/jitter, max attempts and a dead-letter queue. Jobs MUST be idempotent; worker crashes and replays must not create duplicate records or publish partial indices.
- Coalesce rapid consecutive commits by indexing the latest approved target after the running job finishes; do not promise a separate snapshot for every transient head. Support explicit historical commit indexing and reproducible benchmark snapshots. Never starve a requested pinned environment.
- Limit concurrent workers per source, reserve resources for query serving, and enforce CPU, RAM, disk and time budgets. Rate-limit GitHub calls, use Git fetch/conditional requests, and respect upstream limits.

### 8.2 Incremental algorithm (mandatory)

```text
observe refs and policy-eligible targets
resolve immutable commit and full dependency manifest
if already published for this pipeline identity: no-op
compare against last successful compatible snapshot
if non-fast-forward / toolchain / dependency / extractor changes:
    conservatively invalidate affected environments and rebuild as needed
else:
    derive added, modified, deleted and renamed files from Git
    compute reverse import closure and affected metadata/doc references
reuse content-addressed build artifacts only under verified keys
extract affected modules against target environment
reconcile full module/declaration inventory; tombstone deleted records
compute changed type/body/doc/edge/representation hashes
reuse unchanged embeddings and regenerate changed representations only
assemble staged metadata, lexical, vector and graph indexes
validate integrity, security policy, regression smoke tests and counts
publish immutable manifest + artifacts; atomically advance eligible alias
retain prior snapshots; update freshness/health and audit log
```

Correctness takes priority over minimal recomputation. A file-level diff alone is insufficient: changes to notation, typeclasses, attributes, macros, imported declarations or toolchain can affect downstream elaboration without source edits. Conservative full rebuild is mandatory when impact cannot be bounded safely. Source-range shifts update provenance without necessarily re-embedding unchanged text. Deletions/renames MUST remove obsolete records from the new snapshot; historical snapshots retain their own records. Cross-repository pin changes create new environment identities. Embedding cache keys include canonical representation, model/tokenizer revision, normalization, prompt/enrichment version where relevant; reuse only exact matches.

### 8.3 Publication and recovery

Publish only immutable complete snapshots with a manifest listing all source SHAs, dependency graph, toolchain, schema/extractor/model/index versions, counts, coverage, timestamps, licences, checksums, build attestations and policy versions. Use a transactional pointer update/compare-and-swap to prevent stale workers replacing newer aliases. Pin each request or session to a snapshot; concurrent queries must never observe mixed generations. Failed jobs leave the previous snapshot available and visible as stale. Retain at least the last 7 successful snapshots per tracked compatible environment or 30 days, whichever preserves more, plus explicitly pinned benchmark/active-session snapshots; define a documented storage budget and archive/GC procedure before enabling automatic deletion. Backups must include manifests, registry, durable jobs and metadata; rebuildable vectors may be restored from verified artifacts. Test rollback and restore rather than merely documenting them.

### 8.4 Proposed freshness SLOs

These are release requirements to validate on declared hardware, not claims of current performance. Measure from upstream ref visibility using a trusted poll/event clock, not arbitrary author dates. For Tau Ceti compatible extraction, measure from approved tag availability, and report unaudited head lag separately.

| Metric | Production v1 target |
|---|---|
| Ref-change detection | p95 ≤ 10 min; p99 ≤ 20 min with upstream reachable |
| Ordinary incremental publication | Compatible-view targets: p95 ≤ 60 min after eligible change detection, for ≤ 20 touched source modules with unchanged toolchain/manifest and ≤ 200 impacted modules |
| Larger changes / toolchain bump | p95 ≤ 24 h; explicit degraded freshness, no partial compatible snapshot |
| No-op updates | Zero new embedding calls, no unnecessary builds or alias changes |
| Backlog | Alert if an ordinary eligible compatible-view revision is unpublished for > 2 h or a major rebuild > 24 h; alert if a discovery-only head is older than 2 × its coalescing interval |
| Reconciliation | Daily inventory/manifest integrity checks; weekly incremental-versus-clean audit on sampled historical changes |

Report exceptions, upstream outages and security-audit lag independently; do not hide them by resetting the freshness clock. The service must remain usable on its last known good snapshot during updates. If the requested environment is absent, fail closed in compatible mode and offer explicit discovery mode, never silent substitution.

## 9. Security, licensing and governance

Treat repositories, docstrings, API maps, generated descriptions, search queries and cached artifacts as untrusted data. Lean elaboration/import, Lake configuration and tactics can execute code. A public Git repository is not safe by default.

### 9.1 Required controls

- Separate network-enabled fetcher, isolated build/extraction worker, validator/publisher and read-only serving process. Fetcher has no deployment credentials; builds receive no GitHub/API secrets or host mounts. Use disposable microVMs or hardened sandboxed containers (non-root, no Docker socket, no privileged mode, read-only base image, dropped capabilities, network disabled, cgroups, strict filesystem isolation); stronger isolation for external sources. Document the residual risk and prove egress/secret isolation with tests.
- Fetch dependencies and toolchains in a separate controlled step. Verify artifact checksums and trusted provenance before using caches. Repository scripts, hooks, submodules, symlinks, custom build steps and native artifacts are disabled or explicitly reviewed/allowlisted. Build only in isolated workers even for reviewed sources. Never execute an upstream CI workflow with production credentials.
- Prebuilt upstream build outputs (for example Mathlib's `.olean` cache) are executable inputs: importing them can run the code they contain. Before Stage 2, decide by ADR whether they are used. If they are, record how each artifact is matched to its source commit and toolchain and what provenance is verified, fetch them only in the controlled fetch step (never through repository scripts such as `lake exe cache` running outside it), and compare against source builds on sampled revisions as part of the weekly audit. If they are not, size the reference hardware and §8.4 targets for building every dependency from source in the sandbox.
- **Tau Ceti policy:** track main as source text only. No import, compilation, native artifact execution or claimed elaborated metadata from unaudited main. Resolve only tags allowed by the repository's security policy, verify their commit, required audit ancestry and nightly/toolchain conditions; reject moved or unverifiable tags. Apply dependency allowlists and sandboxing independently. If no eligible snapshot exists, retain last known safe snapshot and label main records `source_only`. Do not treat the upstream LLM source audit as certification. Record policy evidence in the manifest. Never automatically grant import eligibility to Tau Ceti merely because it has passed its own checks.
- Separate source and generated text from instructions in every response. Escape structured data, validate schemas, sanitise logs, and test prompt-injection text in comments/docstrings. No retrieved text may change tool permissions, trigger network requests, run commands, access secrets or change registry policy. The public API exposes no arbitrary shell or repo registration operations. Apply auth/rate limits to hosted deployments; admin APIs isolated. Default no collection of private prompts or source contents; opt-in aggregate telemetry with retention limits.
- Enforce strict repository identity, path traversal/symlink protections, size limits, bounded regex/type queries and query timeouts. Verify all artifacts before loading, prohibit unsafe pickle/model deserialization and pin images/dependencies/actions. Supply-chain scans, SBOM and dependency update review are mandatory. Test corrupted artifact, hostile repository and malicious query handling.
- Preserve upstream SPDX/licence and attribution; record source-specific terms and model/data licences. Do not redistribute private or unlicensed material. Store only approved source content; document attribution and takedown/removal process. Do not claim ownership of indexed mathematics.

### 9.2 For Agents, By Agents — development contract

Agents are the primary maintainers and consumers, not trusted administrators. Humans own the release policy, trust registry, benchmark gates, architecture decisions, credentials and any exception to security controls. Agents may propose code, tests, schema migrations, metadata and documentation via PRs; they MUST NOT weaken gates, modify frozen test fixtures to hide failures, self-approve security exceptions, or publish unreviewed artifacts. Require independent review for changes to extraction, trust, publication, schema or benchmarks. Protect the default branch; separate build and publish identities. Enforce least privilege and no self-merge around failed CI.

## 10. Benchmark and testing specification

### 10.1 Dataset construction

Create a committed dataset manifest and reproducible generator, not a hand-picked demo. At minimum:

- 1,200 held-out retrieval queries: at least 300 each from Physlib, Mathlib and Tau Ceti and 300 cross-library/edge/adversarial cases. Stratify by exact lookup, natural-language physics/mathematics, type patterns, premise retrieval, structure/instance discovery, API selection, duplicate candidates and deliberately absent/incompatible results. Include rare namespaces, overloads, Unicode, generated names, Alpha and deprecated declarations. Document per-stratum counts; every core mode has ≥ 100 held-out cases (cases may have multiple labels).
- At least 150 historical agent tasks across the three repositories (≥ 50 physics tasks, ≥ 50 mathematical tasks and ≥ 50 Tau Ceti/external reuse tasks). Freeze each task at its pre-change parent revision and exact dependency graph. Every task must be buildable without breaking §9.1: a Tau Ceti/external reuse task is either a task in a repository that may be elaborated under policy (Physlib, Frontier, or a Tau Ceti audited snapshot) in which external material is relevant reference, or a Tau Ceti task whose frozen parent revision is a policy-eligible audited tag. A task whose parent is unaudited Tau Ceti `main` MUST NOT be built, elaborated or used for Lean-checked evaluation, unless a written, human-approved benchmark exception names the sandbox, network and artifact-handling controls and is recorded in the benchmark manifest; agents MUST NOT grant or widen such an exception (§9.2). Report how many candidate tasks this rule excluded. For retrieval of existing declarations, include only premises available at that revision. Never index the target answer, future PR text, new declaration or generated summaries derived from it. Use historical accepted implementations as one valid reference; allow alternative equivalent correct solutions. Keep benchmark data and ground truth out of the agent's visible workspace.
- Use chronological train/development/test separation and prevent near-duplicate leakage across splits. Include held-out API families and manually adjudicated relevance judgments. For compatibility/adversarial cases use deterministic known truth. Existing external benchmark sets may be added with licence and leakage review; report separately. No tuning on held-out test results. Freeze manifests, query labels, model versions and seeds. Record any benchmark exclusions with rationale before results are inspected.
- Relevance judgments MUST be pooled. For each test query, judge the union of the top 20 results from every system and ablation in §10.2, plus any labels obtained independently of all systems, so that no system is scored only against candidates another system produced. Pool and judge after the systems are frozen for evaluation; version later judgments and re-score every system against them. Unjudged results count as non-relevant; report each system's unjudged rate in its top 10, and extend judging before reporting if any system exceeds 10%.
- Natural-language queries MUST come from text independent of the indexed representation: API-map prose, PR and issue descriptions, community questions, task statements, or authors who have not seen the target's docstring or signature. Queries produced by paraphrasing an indexed docstring or signature form a separate stratum and do not count toward Q05.

### 10.2 Baselines and ablations

Compare (A) grep/ripgrep + file reads and local Lean lookup, (B) lexical-only, (C) dense-only, (D) existing LeanExplore or comparable retrieval on the same corpus where feasible, (E) PhysRAG hybrid, (F) hybrid + graph/API context. For proof tasks include local Loogle/type search and Lean-native search where applicable. Same corpus/environment, same result budgets and identical evaluation dataset; external services with different versions must be labelled non-comparable, not used to claim superiority. Benchmark reranker, graph, informal descriptions and token budgets individually. Report raw results, per-stratum performance, confidence intervals, failures and resource costs; publish machine-readable JSON and human-readable Markdown. No cherry-picked runs.

### 10.3 Release acceptance gates

All thresholds below are proposed contractual release gates; no benchmark has yet been executed. Adjustments require an explicit reviewed ADR and re-baselining, never a silent change. The sampled quality thresholds in Q05–Q08 are provisional: ratify them by ADR before the first test-split evaluation, by reference to development-split results of baselines A and D (§10.2), not of PhysRAG's own components. The ratified values may be lower than those below only if the ADR shows why the stated values are unattainable. All other gates (Q01–Q04, Q09–Q14) are not provisional. Use exact counts for integrity/security, Wilson or paired bootstrap intervals as appropriate for sampled quality metrics. Report macro and per-source/mode results; gates must not be satisfied by easy exact-name queries masking weak semantic retrieval.

| ID | Test / metric | Mandatory threshold |
|---|---|---|
| Q01 | Eligible declaration and module inventory reconciliation | 100% accounted for, zero unexplained omissions/duplicates |
| Q02 | Exact qualified-name lookup on compatible public declarations | 100% correct top-1 for exhaustive indexed names; collision tests pass |
| Q03 | Provenance integrity and graph referential checks | 100% valid internal references or explicit external/unresolved markers; zero fabricated names/ranges |
| Q04 | Compatible-only retrieval, deleted/renamed records and revision isolation | Zero false-compatible results, zero stale deleted records in new snapshot in deterministic suites |
| Q05 | Natural-language retrieval, excluding exact-name queries | Hit@10 ≥ 85% and MRR@10 ≥ 0.65 on each initial source's eligible natural-language stratum |
| Q06 | Multi-premise retrieval (known useful premises) | Macro Recall@20 ≥ 75%; report each source and task difficulty; no source below 65% |
| Q07 | API-map/module selection and duplicate candidate discovery | API Hit@5 ≥ 85% on labelled Physlib queries; duplicate Hit@10 ≥ 90% on positive cases; report false-positive rates on negatives |
| Q08 | Ranking quality | nDCG@10 ≥ 0.75 on graded relevance queries; hybrid must not regress > 2 percentage points against strongest comparable baseline on any core stratum; improve ≥ 5 points on at least one non-exact core stratum |
| Q09 | Bounded output | 100% compliance with response byte/token limits or explicit pagination/budget error; no silent truncation |
| Q10 | Incremental correctness | Canonical record/edge/representation equality vs clean rebuild on ≥ 30 real changes plus synthetic add/edit/delete/rename/force-push/toolchain fixtures (exclude operational timestamps); retrieval parity within documented ANN tolerance |
| Q11 | No-op / crash consistency | Zero duplicate jobs/records, no mixed snapshots, deterministic retry; 100% fault-injection cases pass |
| Q12 | Security and policy | All adversarial tests pass; zero known critical/high vulnerabilities without an explicitly documented non-release exception; no secret exposure or unaudited Tau Ceti execution |
| Q13 | Agent efficiency | §10.4 gates pass on physics tasks and overall; no hidden loss of scientific quality |
| Q14 | Production readiness | Freshness, load, soak, backup/restore and fourth-repository tests pass |

Definitions: Hit@k = fraction of queries with at least one labelled relevant result among top k; Recall@k = mean fraction of all labelled relevant results retrieved per query; MRR@k = mean reciprocal first relevant rank (zero if absent); nDCG@k = normalized discounted cumulative gain over graded labels. Use separate denominators for unanswerable queries, and report false-positive/false-compatibility rates. Correctly returning no results is not a hit on an answerable query. A query is *eligible* for a gate when its labelled relevant records exist, with every field the metric needs, in a snapshot the trust policy allows. For Tau Ceti, elaborated fields (checked signatures, premise edges) come only from audited snapshots, so queries whose answers exist only in unaudited `main` form a separate source-only stratum: report it, but do not count it toward Q05, Q06 or Q08 floors.

### 10.4 End-to-end agent experiments

Use paired tasks with the same initial commit, instructions, model version, effort, budget, sandbox, review rubric and tools, except for retrieval availability. Compare baseline agent with file search and Lean tools versus enhanced agent with PhysRAG. Run ≥ 3 independent attempts per task per condition (≥ 900 attempts for 150 tasks); use identical predeclared budgets, seed where supported and randomized execution order. Record all attempts including failures, retries, setup, cached and uncached input, output and reasoning tokens where exposed, tool calls, context bytes, wall time, total indexing/amortised infrastructure cost and review effort. Provider usage units differ; report cost and token categories separately, not invented token counts. Publish model and hardware details; do not claim improvement for a provider whose usage cannot be measured.

The task is the unit of analysis. Average attempts within each task and condition, then compute paired differences and confidence intervals across tasks (or use an equivalent clustered method); never treat attempts as independent samples. 150 tasks is a floor, not a sample size. Once Stage 3 search is available, and before the test task set is frozen, run a pilot on development-split tasks only to estimate the per-task variance of the paired acceptance difference and of tokens per accepted unit. From it, compute the number of tasks needed for each §10.4 gate to have at least 80% power on the overall set and on the physics subset, assuming no true difference in acceptance and the target 20% token reduction. State explicitly if the non-inferiority bound can only be met with an observed improvement at the planned size. The pilot may increase, never decrease, the task count by drawing more tasks under the frozen selection rules; record the calculation and the enlarged manifest as a new manifest version before any test-split run.

A work unit counts as accepted only if it passes the pinned Lean build and target lint/axiom policy and independently passes semantic/API review against the intended mathematical task. Reviewers must be blinded to retrieval condition where practical; adjudicate disagreements and report them. Track duplicate definitions, unnecessary local lemmas, wrong imports, forbidden dependencies, generality, upstream suitability and human correction time. Failed attempts count in aggregate cost; unfinished output is not accepted. Define efficiency as accepted work units / total tokens, including failed runs, or cost per accepted work unit. Report actual acceptance into Alpha/Physlib separately when observed; benchmark review is a proxy, not actual upstream acceptance.

**Release gate:** paired acceptance-rate difference lower 95% confidence bound ≥ −5 percentage points (non-inferiority); ≥ 20% reduction in aggregate model tokens per accepted unit and positive paired bootstrap evidence of reduction, on overall and physics-task subsets; no increase in incompatible-import or substantive duplicate-definition rate (point estimates; report intervals). No increase in semantic review failures beyond the predeclared 5-point non-inferiority margin. If sample power is inadequate, expand evaluation or defer release; do not declare success on point estimates alone. Report infrastructure costs and latency alongside token savings; investigate regressions even if gates pass. If zero tasks accepted, metric undefined and release fails. Improvements are targets, not promised outcomes.

### 10.5 Automated testing pyramid

| Suite | Required coverage |
|---|---|
| Unit | IDs, canonical hashes, UTF-8, parser boundaries, API citations, ranking, policy, schema validation, cache invalidation and limits |
| Property / fuzz | Idempotence, collision resistance assumptions, malformed JSON/YAML, hostile names, expression normalization, paths, bounds, random graph cycles |
| Integration | Real Lean fixture projects across at least two supported versions; actual repository snapshots; build/extract/index/query and all interfaces |
| Contract | OpenAPI, MCP, SDK/CLI equivalent responses, backward compatibility, typed failures, adapter conformance |
| Data quality | Full inventory, per-kind counts, missing docs, axiom/status flags, source ranges, index ID parity and explicit incomplete extraction |
| Regression | Frozen historical tasks, known duplicate APIs, exact lookups, importability, API-map TODOs, renamed/deleted declarations |
| Security | Prompt injection, malicious repo fixture, egress, credential isolation, bad cache, path traversal, moved tags, resource exhaustion |
| Operations | Duplicate events, missed webhooks, crashes at each stage, network/DB failure, force-push, rollback, concurrency, retention and restore |

Use ≥ 90% branch coverage for core ingestion/policy/publication modules and ≥ 85% overall Python branch coverage, with exceptions documented and independently reviewed. Coverage is not a substitute for semantic assertions. Lean extractor test fixtures must cover namespaces, universes, implicit arguments, notation, generated declarations, mutually recursive definitions, structures, instances, private names, opaque declarations, sorry/axioms and empty roots. No mocked-only critical integration paths.

### 10.6 Performance and reliability

Reference production benchmark host (proposed): Linux, 8 vCPU, 32 GB RAM, SSD/NVMe, CPU serving; document actual storage, CPU model, model versions and corpus counts. Test the full initial corpus and ≥ 2× observed declaration count via real historical environments or representative labelled load data, not just a small fixture. Benchmarks must distinguish cold start, warm cache, indexing and serving.

| Metric | Initial release target |
|---|---|
| Exact lookup warm p95 | ≤ 100 ms server-side |
| Hybrid top-10 warm p95 | ≤ 2 s at 10 concurrent clients, including embedding/reranking, excluding internet transit |
| Graph/API expansion warm p95 | ≤ 3 s at 10 concurrent clients |
| Load | ≥ 5 sustained queries/s for 30 min on reference host, < 1% unexpected errors; publish saturation curve |
| Soak | 72 h with replayed update bursts and query traffic, no mixed snapshots, no unbounded memory/queue growth |
| Availability | 99.5% monthly target for deployed service; synthetic probe every minute, failures/maintenance counted per published SLI |
| Recovery | RPO ≤ 24 h for operational metadata; RTO ≤ 4 h to last verified serving snapshot; exercise restore before release |
| Onboarding | Fourth standard Lean repo added via one registry entry and standard workflow with zero core code changes; demonstrate first sync and subsequent update |

If target hardware is not available, document measured environment, do not claim the performance gate has passed. Resource caps and profiling results must be published. Indexing and querying must be independently scalable. Slow proof applicability checks may be separately budgeted and are excluded from hybrid search latency only if explicitly invoked.

## 11. Repository layout and development workflow

```text
PhysRAG/
├── AGENTS.md                   # mandatory agent instructions
├── README.md                   # install, quickstart, product status
├── SPECIFICATION.md            # normative contract
├── pyproject.toml / uv.lock
├── config/                     # sources, policies, defaults, schema
├── schemas/                    # declaration, manifest, API contracts
├── extractor/                  # Lean-native extraction + version adapters
├── src/physrag/
│   ├── registry/              # source and dependency resolution
│   ├── ingestion/             # fetch, jobs, invalidation, staging
│   ├── extraction/            # adapter interfaces and normalisation
│   ├── enrichment/            # optional generated descriptions, embeddings
│   ├── storage/               # repository interfaces, migrations
│   ├── indexing/              # lexical, vectors, structural, graph
│   ├── retrieval/             # ranking, context, compatibility
│   ├── api/                   # REST / MCP / CLI / Python SDK
│   ├── security/              # policies, isolation contracts
│   └── operations/            # metrics, health, recovery
├── integrations/              # Arena/Frontier and agent skills
├── tests/                     # unit, integration, contracts, security, ops
├── benchmarks/                # datasets, runners, baselines, reports
├── deploy/                    # containers, compose, migrations, monitoring
├── docs/                      # architecture, ADRs, runbooks, licences
└── .github/workflows/          # CI, release, benchmark and security gates
```

This layout specifies boundaries, not an obligation to create empty directories. Keep core library logic independent of FastAPI, MCP, GitHub and model providers. Typed interfaces, structured exceptions, explicit dependencies, immutable artifacts and deterministic serialisation are mandatory. Enforce Ruff formatting/lint, strict type checking on core packages, pytest and coverage; Lean code must build on every supported toolchain. Pin all dependency versions, use reproducible lockfiles and container images, and never commit secrets, model weights or generated indexes. Document API/schema semver, migration compatibility, snapshot invalidation rules and rollback. Provide package builds and release checksums/SBOM; self-hosted deployment and offline local use must not require paid credentials.

### 11.1 Required commands (contract, not existing commands)

```bash
uv sync --locked
physrag doctor
physrag sources validate --config config/sources.yaml
physrag sync --all                 # reconcile and enqueue/execute safely
physrag status --json
physrag search "Poisson bracket" --environment <id> --json
physrag serve                     # REST
physrag mcp serve                 # MCP
physrag benchmark run --suite release --manifest <path>
physrag snapshot verify <id>
physrag snapshot rollback --to <id>  # authorised operator only
```

Provide a one-command documented startup using Docker Compose; a downloadable validated index bundle or explicit bootstrap process; a clean-machine quickstart; and an agent-consumable setup skill. Separate admin and consumer commands. All examples must be exercised in CI or marked as conceptual. Build and deploy must not depend on a developer's local paths.

### 11.2 CI and release automation

PR CI: schema/format/types/unit/fixture integration, security checks and relevant retrieval regressions. Main CI: full corpus smoke, artifact verification, migration test and baseline deltas. Scheduled jobs: full integrity reconciliation, real-corpus retrieval regression, dependency/vulnerability scans, historical incremental parity and freshness probes. Release pipeline: full benchmark suite and agent evaluation on frozen manifests, build signed/checksummed artifacts, publish only after independent gate review. Long/expensive suites may run outside PR CI but are mandatory before release. CI failure blocks merge/publish; no automatic edits to expected outputs. Pin GitHub Actions by commit, set minimal permissions, and never use privileged contexts to execute untrusted PR code.

### 11.3 Observability and operations

Expose structured logs and metrics by job, source, environment and snapshot: observed/published SHAs, update lag, backlog age, retry counts, extraction counts/errors, cache hits, changed embeddings, per-stage latency, query p50/p95/p99, result counts, no-match rates, compatible-filter counts, rate limits, resource usage, estimated response tokens and storage. Do not log full private queries by default. Health endpoints separate liveness, readiness and freshness; readiness means a valid snapshot is serviceable, not that latest is current. Alert on failed publication, lag, integrity, disk pressure, error rates and audit-policy changes. Provide a runbook for each alert, including remediation, rollback, recovery, reindex and new toolchain onboarding. Document deployment ownership and escalation paths before public release.

## 12. Delivery sequence and definition of done

Stages are implementation dependencies, not permission to release incomplete functionality. Each produces working, tested code and documented evidence. Do not call an intermediate milestone production-ready.

| Stage | Deliverables | Exit evidence |
|---|---|---|
| 1 — Contracts and baselines | D01, D11 foundations; architecture ADRs (including serving engines and upstream build-cache trust), threat model, benchmark manifests and frozen selection rules | Real repo manifests resolved; baseline reproducible; test fixtures and CI green |
| 2 — Complete ingestion | D02, D03; all three corpora, compatible environments, safe Tau Ceti handling | Inventory reconciliation, exact-type/source samples, no unexplained omissions |
| 3 — Search and context | D04, D05, D06; all modes and interfaces | Q05–Q08 thresholds ratified before test-split evaluation; Q01–Q09, interface parity, local agent consumes real results; agent-experiment pilot and power calculation |
| 4 — Live pipeline | D07, D08, D10; durable jobs, indexing, publication, monitoring and recovery | Q10–Q12; fourth repo; simulated missed events and force-push; restore drill |
| 5 — Product integration | D12, D09; Arena pack, Writer adapter, end-to-end benchmark and load/soak | Q13–Q14 and all SLO evidence; documentation and security review |
| 6 — v1.0 release | All D01–D12 | Reproducible release bundle, accepted gate report, independent release approval |

### Definition of done (release-blocking checklist)

- [ ] All three source repositories indexed according to trust policy; compatible and discovery views work independently.
- [ ] Fourth repository onboarded by configuration only, including an actual update.
- [ ] Exact declaration-level extraction and all inventory/revision checks pass.
- [ ] All retrieval modes and agent interfaces operate on real corpus snapshots.
- [ ] No manual intervention needed for normal repository updates; stale/failed jobs visible and recoverable.
- [ ] Incremental index matches clean extraction; rollback and restore tested.
- [ ] No unsafe Tau Ceti execution, implicit dependency changes or secret leakage.
- [ ] All benchmark thresholds Q01–Q14 met and published with raw evidence.
- [ ] Real agents demonstrate lower aggregate tokens per accepted contribution with preserved quality.
- [ ] Self-hosted deployment, clean-machine quickstart, documentation and agent skill tested.
- [ ] Maintainers approve security, operational ownership, licence and release readiness.

### Strict instructions to implementing agents

Read this document and `AGENTS.md` before writing code. Work in small independently testable changes, each linked to a deliverable ID and acceptance criterion. Write or update tests with implementation; do not invent benchmark numbers, source declarations, completed work or security guarantees. Preserve backward-compatible contracts unless a migration and ADR are approved. Reuse proven tools after inspecting their actual interfaces and licences; do not create unnecessary abstractions or duplicate existing libraries. Never weaken security or quality gates to make a task pass. If a dependency/toolchain is unsupported, fail explicitly, document the limitation and propose a remedy. Every PR must identify affected contracts, tests run and results, outstanding risks, operational impact and reproducible evidence. Update documentation and examples with code. A task marked complete without verifiable acceptance evidence is incomplete.

## 13. Reference resources and implementation research

### Primary repositories and upstream standards

- [PhysRAG](https://github.com/Sudo-RR/PhysRAG.git)
- [Physlib](https://github.com/leanprover-community/physlib.git) · [AGENTS](https://github.com/leanprover-community/physlib/blob/master/AGENTS.md) · [AI policy](https://github.com/leanprover-community/physlib/blob/master/AI-POLICY.md) · [API map guide](https://github.com/leanprover-community/physlib/blob/master/docs/API_MAP_GUIDE.md)
- [Mathlib4](https://github.com/leanprover-community/mathlib4.git) · [Mathlib documentation](https://leanprover-community.github.io/mathlib4_docs/) · [contribution guide](https://leanprover-community.github.io/contribute/index.html)
- [Tau Ceti](https://github.com/TauCetiProject/TauCeti.git) · [security policy](https://github.com/TauCetiProject/TauCeti/blob/main/SECURITY.md) · [toolchain tags](https://github.com/TauCetiProject/TauCeti/blob/main/docs/toolchain-tags.md) · [TauCetiRoadmap](https://github.com/TauCetiProject/TauCetiRoadmap) · [TauCetiReview](https://github.com/TauCetiProject/TauCetiReview)
- [Physlib Arena](https://physlib-arena.com/) · [PhyslibFrontier-meta](https://github.com/physlib-community/PhyslibFrontier-meta) · [Writer](https://github.com/physlib-community/PhyslibFrontier-meta/tree/main/Writer) · [Reviewer](https://github.com/physlib-community/PhyslibFrontier-meta/tree/main/Reviewer)

### Retrieval and extraction foundations

- [LeanExplore](https://github.com/lean-explore/lean-explore) · [extraction pipeline](https://github.com/lean-explore/lean-explore/blob/main/docs/extraction-pipeline.md) · [paper](https://arxiv.org/abs/2506.11085): existing hybrid search and custom corpus extraction; reuse/benchmark rather than rebuild blindly.
- [PhyslibSearch](https://physlibsearch.net/docs): evaluate as a Physlib-specific baseline or optional adapter; verify corpus versions and actual API before use.
- [Loogle](https://loogle.lean-lang.org/) · [Reservoir package](https://reservoir.lean-lang.org/@nomeata/loogle): exact/type-pattern search.
- [doc-gen4](https://github.com/leanprover/doc-gen4): source-linked structured Lean documentation extraction.
- [LeanDojo](https://leandojo.readthedocs.io/en/latest/): premise and tactic traces; historical theorem-proving benchmark methodology.
- [leagent](https://github.com/leanprover/leagent): investigate declaration/closure extraction; validate toolchain compatibility.
- [Lean reference](https://lean-lang.org/doc/reference/latest/): language and metaprogramming contracts.
- [Physlib City](https://github.com/Sudo-RR/Physlib-knowledge-graph): evaluate reuse of dependency extraction, not UI.
- [Lean LSP MCP](https://github.com/oOo0oOo/lean-lsp-mcp): optional proof-state integration; preserve sandbox boundaries.
- [GitHub workflow event docs](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows): scheduled events can be delayed; use independent reconciliation for production freshness.

## 14. Decisions requiring ratification and current status

As of 3 December 2026, the PhysRAG repository contains an initial README and Apache-2.0 licence. The specification is a proposed contract, not a claim that the pipeline exists. Repository metadata, source configurations and Tau Ceti policy were inspected; no extraction, model benchmark, security audit, live deployment or integration test has been run for PhysRAG.

The chosen primary stack, 5-minute polling, compatibility modes, response limits, benchmark sample sizes, release thresholds, reference hardware and retention/SLO policies are engineering proposals requiring maintainer ratification. The deployment host, operating budget, authentication approach, approved model licence, supported Lean version matrix, long-term artifact storage owner, lexical engine and vector index for the snapshot bundle, whether prebuilt upstream build caches are trusted, the coalescing interval for unpinned heads, and the policy for any Tau Ceti benchmark exception remain open. Establish ADRs for these before production deployment; do not use open decisions as a reason to build unsafe defaults. Historical model comparisons may require substantial compute; secure a budget before the release evaluation. If provider usage is restricted, use approved alternatives and report any limitation. No performance or upstream acceptance claim is permitted until measured evidence exists.

**Success is a reliable, continuously updated mathematical retrieval product used by agents to produce better, reusable code—not a demonstration that a vector database can search Lean files.**
