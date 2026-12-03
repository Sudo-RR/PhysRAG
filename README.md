# PhysRAG

Versioned, agent-first retrieval infrastructure for formalised mathematics and physics: Physlib, Mathlib and other approved Lean repositories.

**Status:** pre-alpha, in Stage 1 of the [specification](SPECIFICATION.md). There is no search service yet. The repository holds the development scaffold and the `physrag doctor` environment check.

## Development

You need [uv](https://docs.astral.sh/uv/) and git. uv installs Python 3.12 if it is missing.

```bash
uv sync --locked
uv run physrag doctor
uv run ruff format --check
uv run ruff check
uv run mypy
uv run pytest
```

Agents working on this repository: read [AGENTS.md](AGENTS.md) first.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
