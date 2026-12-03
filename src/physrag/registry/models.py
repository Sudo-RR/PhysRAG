"""Typed form of the source registry. Field meanings are documented in sources.schema.json."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Tier(StrEnum):
    REVIEWED = "reviewed"
    ALPHA = "alpha"
    LIBRARY = "library"
    EXTERNAL = "external"


class Adapter(StrEnum):
    LEAN4_LAKE = "lean4_lake"


class DependencyPolicy(StrEnum):
    MANIFEST_LOCKED = "manifest_locked"


class HeadView(StrEnum):
    COMPATIBLE = "compatible"
    DISCOVERY = "discovery"


class SourceTrust(StrEnum):
    APPROVED = "approved"
    EXTERNAL = "external"


class HeadHandling(StrEnum):
    ELABORATE = "elaborate"
    SOURCE_ONLY = "source_only"


class Execution(StrEnum):
    ISOLATED = "isolated"
    AUDITED_TAGS_ONLY_ISOLATED = "audited_tags_only_isolated"


@dataclass(frozen=True, slots=True)
class FixedRef:
    """Build exactly this ref."""

    ref: str


@dataclass(frozen=True, slots=True)
class PolicyTagSelector:
    """Build only the tags that the named policy module declares eligible."""

    policy: str


type ElaborationRef = FixedRef | PolicyTagSelector


@dataclass(frozen=True, slots=True)
class Root:
    module: str
    tier: Tier


@dataclass(frozen=True, slots=True)
class Licence:
    spdx: str


@dataclass(frozen=True, slots=True)
class UpdatePolicy:
    poll_seconds: int
    track_dependency_pins: bool
    head_view: HeadView
    head_publish_interval_seconds: int | None


@dataclass(frozen=True, slots=True)
class TrustPolicy:
    source: SourceTrust
    head: HeadHandling
    execution: Execution
    policy_url: str | None


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    url: str
    ref: str
    elaboration_ref: ElaborationRef | None
    adapter: Adapter
    roots: tuple[Root, ...]
    documents: tuple[str, ...]
    dependency_policy: DependencyPolicy
    licence: Licence
    update: UpdatePolicy
    trust: TrustPolicy
    enabled: bool


@dataclass(frozen=True, slots=True)
class Registry:
    schema_version: int
    allowed_hosts: tuple[str, ...]
    sources: tuple[Source, ...]
