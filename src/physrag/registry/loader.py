"""Load the source registry: size-capped read, strict YAML, JSON Schema, then cross-field checks.

The registry decides what PhysRAG fetches and how far it trusts it, so loading is
deliberately unforgiving: YAML aliases, duplicate keys and unknown fields are
errors, and every problem found is reported, not just the first. The strict reading is
shared with other configuration documents, in :mod:`physrag.documents`.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Final, cast

from jsonschema import Draft202012Validator

from physrag.documents import DocumentInvalid, check_document, parse_yaml, read_text
from physrag.registry.checks import Problem, check_registry
from physrag.registry.models import (
    Adapter,
    DependencyPolicy,
    ElaborationRef,
    Execution,
    FixedRef,
    HeadHandling,
    Licence,
    PolicyTagSelector,
    Registry,
    Root,
    Source,
    SourceTrust,
    Tier,
    TrustPolicy,
    UpdatePolicy,
)

MAX_REGISTRY_BYTES: Final = 256 * 1024
SCHEMA_RESOURCE: Final = "sources.schema.json"
WHAT: Final = "source registry"


class RegistryInvalid(DocumentInvalid):
    """The registry could not be read, or it broke at least one rule."""

    def __init__(self, problems: Iterable[Problem]) -> None:
        super().__init__(problems, WHAT)


def load_schema() -> dict[str, Any]:
    """The committed JSON Schema for the registry."""
    text = files("physrag.registry").joinpath(SCHEMA_RESOURCE).read_text(encoding="utf-8")
    return cast("dict[str, Any]", json.loads(text))


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def _elaboration_ref(raw: Mapping[str, Any] | None) -> ElaborationRef | None:
    if raw is None:
        return None
    if "ref" in raw:
        return FixedRef(ref=raw["ref"])
    return PolicyTagSelector(policy=raw["policy"])


def _source(raw: Mapping[str, Any]) -> Source:
    update, trust = raw["update"], raw["trust"]
    return Source(
        id=raw["id"],
        url=raw["url"],
        ref=raw["ref"],
        elaboration_ref=_elaboration_ref(raw.get("elaboration_ref")),
        subdirectory=raw.get("subdirectory"),
        adapter=Adapter(raw["adapter"]),
        roots=tuple(Root(module=root["module"], tier=Tier(root["tier"])) for root in raw["roots"]),
        exclude=tuple(raw.get("exclude", ())),
        documents=tuple(raw.get("documents", ())),
        dependency_policy=DependencyPolicy(raw["dependency_policy"]),
        licence=Licence(spdx=raw["licence"]["spdx"]),
        update=UpdatePolicy(
            poll_seconds=update["poll_seconds"],
            track_dependency_pins=update["track_dependency_pins"],
        ),
        trust=TrustPolicy(
            source=SourceTrust(trust["source"]),
            head=HeadHandling(trust.get("head", HeadHandling.ELABORATE)),
            execution=Execution(trust["execution"]),
            policy_url=trust.get("policy_url"),
        ),
        enabled=raw.get("enabled", True),
    )


def _reraise(invalid: DocumentInvalid) -> RegistryInvalid:
    return RegistryInvalid(invalid.problems)


def parse_registry(text: str) -> Registry:
    """Parse and check registry text; raise :class:`RegistryInvalid` listing every problem."""
    try:
        document = parse_yaml(text, WHAT)
        check_document(document, _validator(), WHAT)
    except DocumentInvalid as invalid:
        raise _reraise(invalid) from None
    raw = cast("Mapping[str, Any]", document)
    registry = Registry(
        schema_version=raw["schema_version"],
        allowed_hosts=tuple(raw["allowed_hosts"]),
        sources=tuple(_source(source) for source in raw["sources"]),
    )
    problems = check_registry(registry)
    if problems:
        raise RegistryInvalid(problems)
    return registry


def load_registry(path: Path) -> Registry:
    """Read, parse and check a registry file of at most :data:`MAX_REGISTRY_BYTES`."""
    try:
        text = read_text(path, MAX_REGISTRY_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise _reraise(invalid) from None
    return parse_registry(text)
