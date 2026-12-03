"""What a tag-selection policy module returns: every tag it considered, with its verdict."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from physrag.resolve.git import CachedRepository
from physrag.resolve.ledger import TagLedger


class TagKind(StrEnum):
    SNAPSHOT = "snapshot"
    TOOLCHAIN = "toolchain"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class TagCandidate:
    tag: str
    kind: TagKind
    object_id: str
    commit: str | None
    reasons: tuple[str, ...]

    @property
    def eligible(self) -> bool:
        return not self.reasons

    def to_json(self) -> dict[str, object]:
        return {
            "tag": self.tag,
            "kind": str(self.kind),
            "object": self.object_id,
            "commit": self.commit,
            "eligible": self.eligible,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class TagSelection:
    """The policy's evidence (SPECIFICATION §9.1: "record policy evidence in the manifest")."""

    policy: str
    mainline: str | None
    cursor: str | None
    selected: TagCandidate | None
    candidates: tuple[TagCandidate, ...]
    problems: tuple[str, ...]
    notes: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        return {
            "policy": self.policy,
            "mainline": self.mainline,
            "cursor": self.cursor,
            "selected": self.selected.tag if self.selected else None,
            "candidates": [candidate.to_json() for candidate in self.candidates],
            "problems": list(self.problems),
            "notes": list(self.notes),
        }


class TagPolicy(Protocol):
    """A named policy module that decides which of a repository's tags may be built."""

    @property
    def name(self) -> str: ...

    @property
    def repository(self) -> str:
        """The one repository it applies to, as :func:`physrag.registry.checks.comparable_url`."""
        ...

    def select(self, repository: CachedRepository, ledger: TagLedger) -> TagSelection: ...
