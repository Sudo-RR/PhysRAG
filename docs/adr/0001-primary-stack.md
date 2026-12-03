# ADR 0001: Primary stack

- **Status:** Proposed
- **Date:** 2026-12-03
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §6.1, §9.1, §11, §14

## Context

[SPECIFICATION §6.1](../../SPECIFICATION.md#61-deployment-architecture) recommends a stack. §14 says that choice is a proposal until maintainers ratify it. Stage 1 code (pull requests 1 to 3) already uses part of it, so this record fixes what is in use and what later stages will add.

Constraints from the specification:

- **Independent core.** Core logic must not depend on FastAPI, MCP, GitHub or model providers (§11).
- **Separate roles.** Fetching, building, publishing and serving run as separate roles. Builds run in isolated workers (§9.1).
- **Same serving everywhere.** Hosted, self-hosted and offline local deployments serve the same snapshot bundle with the same code (§6.1).
- **No paid credentials.** Self-hosted and offline use must not need paid credentials (§11).
- **Not required initially.** No Neo4j, orchestration framework or hosted LLM dependency (§6.1).

## Decision

| Concern | Choice | State |
| --- | --- | --- |
| Language | Python 3.12 | In use |
| Packaging | uv 0.13.12 with `uv.lock`, hatchling build backend, src layout | In use |
| Quality gates | Ruff format and lint, strict mypy, pytest with branch coverage gates | In use |
| CLI | `argparse` from the standard library | In use |
| Configuration | YAML validated by JSON Schema 2020-12 (`jsonschema`), read by a hardened PyYAML loader | In use |
| Core data models | Frozen dataclasses with explicit `to_json`; no framework types in core | In use |
| Git access | The system `git` binary in a subprocess with hardened settings ([`resolve/git.py`](../../src/physrag/resolve/git.py)) | In use |
| Lean | Extraction binaries built per supported Lean toolchain, run only in isolated workers | Stage 2 |
| API schemas | Pydantic v2, only in the API layer, where it generates OpenAPI | Stage 3 |
| REST | FastAPI | Stage 3 |
| MCP | The official MCP Python SDK | Stage 3 |
| Search serving | The immutable snapshot bundle; engines chosen by [ADR 0003](0003-serving-engines.md) | Stage 3 |
| Mutable state | PostgreSQL, only for the registry, durable jobs and leases, alias pointers, the audit log and aggregate telemetry | Stage 4 |
| Job queue | A table in PostgreSQL with leases (`SELECT … FOR UPDATE SKIP LOCKED`), heartbeats and a dead-letter state; no separate broker | Stage 4 |
| Artifacts | S3-compatible object storage, with a local-filesystem backend for offline use | Stage 4 |
| Deployment | OCI container images pinned by digest; Docker Compose for one node; scheduler, fetcher, worker, publisher and server as separate processes | Stage 4 |

**Platforms:**
- Development, the CLI and offline local serving run on Linux, macOS and Windows.
- Isolated build and extraction workers run on Linux only, because the required isolation (§9.1) is built from Linux microVMs or hardened containers.

## Options considered

- **Pydantic for core models.** Rejected for core. It would put a framework type into every layer. The registry already validates against a committed JSON Schema, which non-Python tools can read too. Pydantic stays in the API layer, where its OpenAPI output is the point.
- **click or typer for the CLI.** Not needed. `argparse` covers subcommands, and every dependency is one more thing to pin and review.
- **libgit2 (pygit2), dulwich or GitPython for Git.**
  - Not chosen. The resolver needs partial clone, `transfer.fsckObjects`, protocol allow-lists and redirect refusal.
  - Git itself provides all of these, and CI already tests them on Linux and Windows.
  - A second Git implementation would be one more parser of untrusted data.
- **Celery, Redis or another broker for jobs.** Not chosen. PostgreSQL already holds the durable state, so a lease table there keeps one source of truth for job state and backups (§8.3). Revisit if measured job throughput needs more.
- **Serving from PostgreSQL** (full-text search or pgvector). Ruled out by §6.1: its full-text ranking is not BM25, and mutable tables cannot give snapshot isolation.

## Consequences

- Stage 1 to 3 code keeps the core free of framework types, and the API layer converts at its boundary.
- PostgreSQL holds no search data, and the server reads only snapshot files. A database outage stops updates, not search.
- Production builds need Linux hosts with microVM or hardened container support. A Windows or macOS machine can resolve sources and serve a snapshot, but cannot build one.
- Each later stage that adds a component from the table pins it in `uv.lock` or by image digest, and says so in its pull request.

**Still open:**
- the PostgreSQL major version;
- the Python upgrade policy (when to move past 3.12);
- the embedding model and its licence (§14). These need their own records.
