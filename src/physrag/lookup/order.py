"""The lookup order: which libraries a lookup groups its hits into, and in what order.

ADR 0005 (decision 1) looks in Physlib, then Physlib Alpha, then Mathlib, and puts
Mathlib first for a mathematics question. The order is a setting, kept in
``config/lookup.yaml``, so it can change without code. Each library is one or more roots
of the source registry, and every root of every enabled source belongs to exactly one
library, so nothing indexed is left out of a lookup.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Final, cast

from jsonschema import Draft202012Validator

from physrag.documents import DocumentInvalid, check_document, parse_yaml, read_text
from physrag.registry.checks import Problem
from physrag.registry.models import Registry

MAX_ORDER_BYTES: Final = 64 * 1024
MAX_PER_LIBRARY: Final = 50  # also the schema's maximum for per_library
SCHEMA_RESOURCE: Final = "lookup.schema.json"
WHAT: Final = "lookup order"


class OrderInvalid(DocumentInvalid):
    """The lookup order could not be read, or it broke at least one rule."""

    def __init__(self, problems: list[Problem]) -> None:
        super().__init__(problems, WHAT)


@dataclass(frozen=True, slots=True)
class LibraryRoot:
    source: str
    module: str


@dataclass(frozen=True, slots=True)
class Library:
    id: str
    name: str
    roots: tuple[LibraryRoot, ...]


@dataclass(frozen=True, slots=True)
class LookupOrder:
    libraries: tuple[Library, ...]
    """The libraries a lookup searches, in order: those switched off are not here."""
    mathematics_first: str
    per_library: int
    off: tuple[Library, ...] = ()
    """Libraries switched off (``enabled: false``): their rows are never served."""

    def ordered(self, *, mathematics: bool) -> tuple[Library, ...]:
        """The libraries in the order a lookup shows them."""
        if not mathematics:
            return self.libraries
        first = [library for library in self.libraries if library.id == self.mathematics_first]
        return (*first, *(library for library in self.libraries if library not in first))

    def library_of(self) -> dict[LibraryRoot, Library]:
        """Each root's library, among the libraries switched on."""
        return {root: library for library in self.libraries for root in library.roots}

    def switched_off(self) -> frozenset[LibraryRoot]:
        """The roots of the libraries switched off."""
        return frozenset(root for library in self.off for root in library.roots)


def load_schema() -> dict[str, Any]:
    """The committed JSON Schema for the lookup order."""
    text = files("physrag.lookup").joinpath(SCHEMA_RESOURCE).read_text(encoding="utf-8")
    return cast("dict[str, Any]", json.loads(text))


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def _library(raw: Mapping[str, Any]) -> Library:
    return Library(
        id=raw["id"],
        name=raw["name"],
        roots=tuple(LibraryRoot(root["source"], root["module"]) for root in raw["roots"]),
    )


def _problems(order: LookupOrder, registry: Registry, listed: tuple[Library, ...]) -> list[Problem]:
    problems: list[Problem] = []
    registered = {
        LibraryRoot(source.id, root.module): source
        for source in registry.sources
        for root in source.roots
    }
    seen_ids: set[str] = set()
    placed: dict[LibraryRoot, str] = {}
    for index, library in enumerate(listed):
        where = f"libraries[{index}]"
        if library.id in seen_ids:
            problems.append(Problem(f"{where}.id", f"library {library.id} again"))
        seen_ids.add(library.id)
        for number, root in enumerate(library.roots):
            at = f"{where}.roots[{number}]"
            if root in placed:
                problems.append(
                    Problem(at, f"{root.source} {root.module} is already in {placed[root]}")
                )
                continue
            placed[root] = library.id
            if root not in registered:
                problems.append(
                    Problem(at, f"the registry has no root {root.module} in source {root.source}")
                )
    if order.mathematics_first not in {library.id for library in order.libraries}:
        problems.append(
            Problem(
                "mathematics_first",
                f"no library has the ID {order.mathematics_first}",
            )
        )
    if not order.libraries:
        problems.append(Problem("libraries", "every library is switched off"))
    for root, source in registered.items():
        if source.enabled and root not in placed:
            problems.append(
                Problem("libraries", f"root {root.module} of source {root.source} is in no library")
            )
    return problems


def parse_order(text: str, registry: Registry) -> LookupOrder:
    """Parse the lookup order and check it against the registry; raise
    :class:`OrderInvalid` listing every problem."""
    try:
        document = parse_yaml(text, WHAT)
        check_document(document, _validator(), WHAT)
    except DocumentInvalid as invalid:
        raise OrderInvalid(list(invalid.problems)) from None
    raw = cast("Mapping[str, Any]", document)
    listed = tuple(_library(library) for library in raw["libraries"])
    on = [library.get("enabled", True) for library in raw["libraries"]]
    order = LookupOrder(
        libraries=tuple(library for library, keep in zip(listed, on, strict=True) if keep),
        mathematics_first=raw["mathematics_first"],
        per_library=raw["per_library"],
        off=tuple(library for library, keep in zip(listed, on, strict=True) if not keep),
    )
    problems = _problems(order, registry, listed)
    if problems:
        raise OrderInvalid(problems)
    return order


def load_order(path: Path, registry: Registry) -> LookupOrder:
    """Read the lookup order, at most :data:`MAX_ORDER_BYTES`, and check it."""
    try:
        text = read_text(path, MAX_ORDER_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise OrderInvalid(list(invalid.problems)) from None
    return parse_order(text, registry)
