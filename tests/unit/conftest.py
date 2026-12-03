from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def committed_registry() -> Path:
    return REPO_ROOT / "config" / "sources.yaml"


@pytest.fixture
def source() -> dict[str, Any]:
    """A minimal valid approved source."""
    return {
        "id": "example",
        "url": "https://github.com/example/Example.git",
        "ref": "refs/heads/main",
        "adapter": "lean4_lake",
        "roots": [{"module": "Example", "tier": "reviewed"}],
        "dependency_policy": "manifest_locked",
        "licence": {"spdx": "Apache-2.0"},
        "update": {"poll_seconds": 300, "track_dependency_pins": True},
        "trust": {"source": "approved", "execution": "isolated"},
    }


@pytest.fixture
def audited_source() -> dict[str, Any]:
    """A minimal valid external source built only from audited tags (Tau Ceti's policy)."""
    return {
        "id": "external",
        "url": "https://github.com/TauCetiProject/TauCeti.git",
        "ref": "refs/heads/main",
        "elaboration_ref": {"select": "policy_eligible_tags", "policy": "tauceti_security"},
        "adapter": "lean4_lake",
        "roots": [{"module": "TauCeti", "tier": "external"}],
        "dependency_policy": "manifest_locked",
        "licence": {"spdx": "Apache-2.0"},
        "update": {"poll_seconds": 300, "track_dependency_pins": True},
        "trust": {
            "source": "external",
            "head": "source_only",
            "execution": "audited_tags_only_isolated",
            "policy_url": "https://github.com/TauCetiProject/TauCeti/blob/main/SECURITY.md",
        },
    }


@pytest.fixture
def document(source: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "allowed_hosts": ["github.com"], "sources": [source]}
