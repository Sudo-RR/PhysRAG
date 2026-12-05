"""Benchmark documents shared by the tests."""

from __future__ import annotations

from typing import Any


def source_entry(source_id: str, url: str, module: str, **extra: Any) -> dict[str, Any]:
    """One registry entry for an approved Lake source with a single reviewed root."""
    entry: dict[str, Any] = {
        "id": source_id,
        "url": url,
        "ref": "refs/heads/main",
        "adapter": "lean4_lake",
        "roots": [{"module": module, "tier": "reviewed"}],
        "dependency_policy": "manifest_locked",
        "licence": {"spdx": "Apache-2.0"},
        "update": {"poll_seconds": 300, "track_dependency_pins": True},
        "trust": {"source": "approved", "execution": "isolated"},
    }
    entry.update(extra)
    return entry


def registry_document(*sources: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "allowed_hosts": ["github.com"], "sources": list(sources)}


def rules_document() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "version": 1,
        "status": "proposed",
        "seed": "test-seed-0001",
        "splits": [
            {"name": "train", "from": "2026-01-01", "to": "2026-01-31"},
            {"name": "development", "from": "2026-02-01", "to": "2026-02-28"},
            {"name": "test", "from": "2026-03-01", "to": "2026-03-31"},
        ],
        "tasks": {
            "categories": {"example": "physics"},
            "draw": {"development": 2, "test": 3},
            "max_lean_files": 2,
            "environment_files": ["lean-toolchain", "lake-manifest.json"],
            "exclude_authors": [r"\[bot\]$"],
            "exclude_subjects": ["Revert ", "Merge branch "],
        },
    }
