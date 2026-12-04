"""Load the source registry: size-capped read, strict YAML, JSON Schema, then cross-field checks.

The registry decides what PhysRAG fetches and how far it trusts it, so loading is
deliberately unforgiving: YAML aliases, duplicate keys and unknown fields are
errors, and every problem found is reported, not just the first.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable, Mapping
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Final, cast

import yaml
from jsonschema import Draft202012Validator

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
WHOLE_FILE: Final = "(file)"
WHOLE_DOCUMENT: Final = "(document)"


class RegistryInvalid(Exception):
    """The registry could not be read, or it broke at least one rule."""

    def __init__(self, problems: Iterable[Problem]) -> None:
        self.problems = tuple(problems)
        super().__init__(f"{len(self.problems)} problem(s) in the source registry")


class _StrictLoader(yaml.SafeLoader):
    """Safe YAML that also rejects aliases (no expansion bombs) and, via the
    mapping constructor below, duplicate and non-string keys."""

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node | None:
        if self.check_event(yaml.AliasEvent):
            # types-PyYAML leaves peek_event unannotated; it returns the pending Event.
            event: yaml.Event = self.peek_event()  # type: ignore[no-untyped-call]
            # This pure-Python loader always produces yaml.error.Mark positions.
            mark = cast("yaml.error.Mark", event.start_mark)
            raise yaml.composer.ComposerError(None, None, "aliases are not allowed", mark)
        return super().compose_node(parent, index)


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, object]:
    assert isinstance(node, yaml.MappingNode)  # noqa: S101 - guaranteed by the registered tag
    mapping: dict[str, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        if not isinstance(key, str):
            raise yaml.constructor.ConstructorError(
                None, None, f"keys must be strings, not {key!r}", key_node.start_mark
            )
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key {key!r}", key_node.start_mark
            )
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


_StrictLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_schema() -> dict[str, Any]:
    """The committed JSON Schema for the registry."""
    text = files("physrag.registry").joinpath(SCHEMA_RESOURCE).read_text(encoding="utf-8")
    return cast("dict[str, Any]", json.loads(text))


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def _location(path: Iterable[str | int]) -> str:
    text = ""
    for part in path:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += f".{part}" if text else part
    return text or WHOLE_DOCUMENT


def _yaml_problem(error: yaml.YAMLError) -> Problem:
    mark = getattr(error, "problem_mark", None)
    location = f"line {mark.line + 1}, column {mark.column + 1}" if mark else WHOLE_DOCUMENT
    message = getattr(error, "problem", None) or str(error)
    return Problem(location, f"invalid YAML: {message}")


def _parse_yaml(text: str) -> object:
    loader = _StrictLoader(text)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


def _control_character_problems(node: object, path: tuple[str | int, ...] = ()) -> list[Problem]:
    """No registry field needs a control character, and JSON Schema patterns cannot be
    trusted to refuse one: under Python's ``re``, ``$`` also matches before a final newline."""
    if isinstance(node, str):
        if any(unicodedata.category(char) == "Cc" for char in node):
            return [Problem(_location(path), "contains a control character, such as a newline")]
        return []
    if isinstance(node, dict):
        children: Iterable[tuple[str | int, object]] = node.items()
    elif isinstance(node, list):
        children = enumerate(node)
    else:
        return []
    return [
        problem
        for key, child in children
        for problem in _control_character_problems(child, (*path, key))
    ]


def _schema_problems(document: object) -> list[Problem]:
    errors = sorted(
        _validator().iter_errors(document),
        key=lambda error: (
            tuple(f"{p:08d}" if isinstance(p, int) else p for p in error.absolute_path),
            error.message,
        ),
    )
    return [Problem(_location(error.absolute_path), error.message) for error in errors]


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


def parse_registry(text: str) -> Registry:
    """Parse and check registry text; raise :class:`RegistryInvalid` listing every problem."""
    try:
        document = _parse_yaml(text)
    except yaml.YAMLError as error:
        raise RegistryInvalid([_yaml_problem(error)]) from None
    problems = _control_character_problems(document) + _schema_problems(document)
    if problems:
        raise RegistryInvalid(problems)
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
        with path.open("rb") as handle:
            data = handle.read(MAX_REGISTRY_BYTES + 1)
    except OSError as error:
        message = f"cannot be read: {error.strerror or error}"
        raise RegistryInvalid([Problem(WHOLE_FILE, message)]) from None
    if len(data) > MAX_REGISTRY_BYTES:
        message = f"is larger than the {MAX_REGISTRY_BYTES}-byte limit"
        raise RegistryInvalid([Problem(WHOLE_FILE, message)])
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RegistryInvalid([Problem(WHOLE_FILE, "is not valid UTF-8")]) from None
    return parse_registry(text)
