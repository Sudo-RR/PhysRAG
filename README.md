# PhysRAG

Versioned, agent-first retrieval infrastructure for formalised mathematics and physics: Physlib, Mathlib and other approved Lean repositories.

**Status:** pre-alpha, in Stage 1 of the [specification](SPECIFICATION.md). There is no search service yet. The repository holds the development scaffold, the `physrag doctor` environment check, the source registry ([config/sources.yaml](config/sources.yaml)) with its validator, `physrag sources resolve`, architecture decision records in [docs/adr](docs/adr/README.md), and the [threat model](docs/threat-model.md).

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

This pins each source to exact commits and reads its `lean-toolchain`, Lake configuration and `lake-manifest.json`, then fetches every locked dependency commit. It uses Git only: it never checks out, builds or runs anything from the repositories. Tau Ceti is built only from tags its security policy allows ([src/physrag/policy/tauceti_security.py](src/physrag/policy/tauceti_security.py)). Git objects and the tag ledger are cached in `.cache/physrag`; choose another place with `--cache-dir`. On Windows, Git refuses repository paths longer than 220 characters, so a checkout in a deeply nested folder needs a shorter `--cache-dir`. The first run downloads about 150 MB and takes a few minutes. Later runs take well under a minute.

Agents working on this repository: read [AGENTS.md](AGENTS.md) first.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
