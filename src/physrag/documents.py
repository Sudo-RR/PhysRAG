"""Strict reading of the YAML and JSON documents PhysRAG is configured with.

Shared by the source registry and the benchmark files. A document is read under a size cap
and must be UTF-8. YAML may not use aliases, duplicate or non-string keys, and dates stay
strings, so the schema sees exactly what was written. JSON may not repeat a key or use NaN
or Infinity. No string may hold a control character, and every problem found is reported.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Final, NoReturn, cast

import yaml
from jsonschema import Draft202012Validator

from physrag.registry.checks import Problem

WHOLE_FILE: Final = "(file)"
WHOLE_DOCUMENT: Final = "(document)"
_TIMESTAMP_TAG: Final = "tag:yaml.org,2002:timestamp"


class DocumentInvalid(Exception):
    """A document could not be read, or it broke at least one rule."""

    def __init__(self, problems: Iterable[Problem], what: str = "document") -> None:
        self.problems = tuple(problems)
        super().__init__(f"{len(self.problems)} problem(s) in the {what}")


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


class _TextKeysLoader(_StrictLoader):
    """:class:`_StrictLoader` that keeps each key as it is written, so ``1:`` is the key
    ``"1"``. For files written by others whose keys are numbers."""


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.Node) -> dict[str, object]:
    assert isinstance(node, yaml.MappingNode)  # noqa: S101 - guaranteed by the registered tag
    mapping: dict[str, object] = {}
    for key_node, value_node in node.value:
        if isinstance(loader, _TextKeysLoader) and isinstance(key_node, yaml.ScalarNode):
            key: object = key_node.value
        else:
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
# Dates stay strings: the schemas check their format, and a date is never silently a datetime.
_StrictLoader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != _TIMESTAMP_TAG]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def location(path: Iterable[str | int]) -> str:
    """``sources[0].id`` style, or ``(document)`` for the whole document."""
    text = ""
    for part in path:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += f".{part}" if text else part
    return text or WHOLE_DOCUMENT


def read_text(path: Path, max_bytes: int, what: str = "document") -> str:
    """The file's text, read under a size cap; a UTF-8 byte order mark is dropped."""
    try:
        with path.open("rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError as error:
        raise DocumentInvalid(
            [Problem(WHOLE_FILE, f"cannot be read: {error.strerror or error}")], what
        ) from None
    if len(data) > max_bytes:
        raise DocumentInvalid(
            [Problem(WHOLE_FILE, f"is larger than the {max_bytes}-byte limit")], what
        )
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DocumentInvalid([Problem(WHOLE_FILE, "is not valid UTF-8")], what) from None


def parse_yaml(text: str, what: str = "document", *, keys_as_text: bool = False) -> object:
    """One strict YAML document, or :class:`DocumentInvalid` saying where it went wrong.
    With ``keys_as_text``, each key is the text written for it, so ``1:`` gives ``"1"``."""
    loader = _TextKeysLoader(text) if keys_as_text else _StrictLoader(text)
    try:
        return loader.get_single_data()
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else WHOLE_DOCUMENT
        message = getattr(error, "problem", None) or str(error)
        raise DocumentInvalid([Problem(where, f"invalid YAML: {message}")], what) from None
    except RecursionError:
        # The loader is recursive: a deep enough nesting exhausts Python's stack.
        problem = Problem(WHOLE_DOCUMENT, "invalid YAML: nested too deeply")
        raise DocumentInvalid([problem], what) from None
    finally:
        loader.dispose()


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    mapping: dict[str, object] = {}
    for key, value in pairs:
        if key in mapping:
            raise ValueError(f"duplicate key {key!r}")
        mapping[key] = value
    return mapping


def _no_constants(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def parse_json(text: str, what: str = "document") -> object:
    """Strict JSON: no repeated keys, no NaN or Infinity."""
    try:
        return json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_no_constants)
    except ValueError as error:
        # json.JSONDecodeError is a ValueError, as are the two hooks' errors.
        raise DocumentInvalid([Problem(WHOLE_DOCUMENT, f"invalid JSON: {error}")], what) from None


def control_character_problems(node: object, path: tuple[str | int, ...] = ()) -> list[Problem]:
    """No configured field needs a control character, and JSON Schema patterns cannot be
    trusted to refuse one: under Python's ``re``, ``$`` also matches before a final newline."""
    if isinstance(node, str):
        if any(unicodedata.category(char) == "Cc" for char in node):
            return [Problem(location(path), "contains a control character, such as a newline")]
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
        for problem in control_character_problems(child, (*path, key))
    ]


def schema_problems(validator: Draft202012Validator, document: object) -> list[Problem]:
    """Every schema violation, in document order."""
    errors = sorted(
        validator.iter_errors(document),
        key=lambda error: (
            tuple(f"{p:08d}" if isinstance(p, int) else p for p in error.absolute_path),
            error.message,
        ),
    )
    return [Problem(location(error.absolute_path), error.message) for error in errors]


def check_document(
    document: object, validator: Draft202012Validator, what: str = "document"
) -> None:
    """Raise :class:`DocumentInvalid` unless the document is free of control characters and
    matches the schema. Both checks run, so every problem is reported."""
    problems = control_character_problems(document) + schema_problems(validator, document)
    if problems:
        raise DocumentInvalid(problems, what)
