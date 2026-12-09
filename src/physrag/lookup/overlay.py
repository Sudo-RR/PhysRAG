"""Which Mathlib declarations Physlib uses, and a bounded prior that lifts them in Mathlib's
ranking. Experimental and opt-in: only ``physrag quality --overlay`` reads an overlay.

Physlib City's workflow ``elaborated-pilot.yml`` uploads an artifact, ``native-full-evidence``,
that holds:

- ``native.jsonl``: one JSON object per declaration under the roots Physlib, PhyslibAlpha and
  QuantumInfo. Each gives the declaration's full name (``id``) and ``module``, and lists the
  declarations its type and its value refer to directly (``typeReferences`` and
  ``valueReferences``, each a list of ``{"id", "module"}``);
- ``native.sha256``: that file's SHA-256, as ``sha256sum`` writes it;
- ``provenance.json``: the Physlib, Mathlib and extractor revisions it was built from.

``physrag overlay`` reads a downloaded copy of that artifact and keeps, for each Mathlib
declaration referred to, how many declarations of each root refer to it, by type, by value
and by either. Imports are not counted: they say what is available, not what is used. Every
byte of the artifact is untrusted data: it is parsed as JSON, checked field by field and
bounded in size, and nothing in it is run.

The prior adds :data:`WEIGHT` times min(1, ln(1 + n) / ln(1 + :data:`USES_CAP`)) to the
ranking score of a row of the overlay's library, where n counts the declarations of all
three roots that refer to it. It is added only when the lookup orders a library's best
:data:`~physrag.lookup.engine.CANDIDATES` hits, so it never adds or removes a candidate, and
an exact name is answered before any ranking. The weight was chosen on the tuning queries on
9 December 2026: ``docs/lookup.md`` says how.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from physrag.lookup.engine import Lookup

ROOTS: Final = ("Physlib", "PhyslibAlpha", "QuantumInfo")
"""The roots City's metadata covers, kept apart in the overlay."""
KINDS: Final = ("any", "type", "value")
"""What each count in an overlay counts: declarations that refer by type or value, by type,
and by value."""
TARGET_ROOT: Final = "Mathlib"
NATIVE: Final = "native.jsonl"
CHECKSUM: Final = "native.sha256"
PROVENANCE: Final = "provenance.json"
MAX_NATIVE_BYTES: Final = 1 << 30
MAX_LINE_BYTES: Final = 4 << 20
MAX_SMALL_BYTES: Final = 64 << 10
"""The most bytes read of ``native.sha256`` or ``provenance.json``."""
MAX_OVERLAY_BYTES: Final = 64 << 20
OVERLAY_KIND: Final = "physlib-used-mathlib"
OVERLAY_VERSION: Final = 1
WEIGHT: Final = 0.01
USES_CAP: Final = 32
DEFAULT_SOURCE: Final = "physlib"
DEFAULT_LIBRARY: Final = "mathlib"
_REVISION = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


class OverlayError(Exception):
    """An artifact or overlay could not be read, broke a rule, or does not fit the index."""


@dataclass(frozen=True, slots=True)
class Uses:
    """Who refers to one Mathlib declaration."""

    module: str
    counts: Mapping[str, tuple[int, int, int]]
    """For each root that refers to it: how many of its declarations do, as :data:`KINDS`."""

    @property
    def total(self) -> int:
        """How many declarations of any root refer to it."""
        return sum(count[0] for count in self.counts.values())


@dataclass(frozen=True, slots=True)
class Overlay:
    """The Mathlib declarations a Physlib revision refers to."""

    source: str
    """The registry source whose index commit must be :attr:`physlib`."""
    library: str
    """The lookup library whose rows the prior lifts."""
    physlib: str
    mathlib: str
    """The Mathlib revision Physlib was built against, which may differ from the index's."""
    extractor: str
    native_sha256: str
    declarations: Mapping[str, Uses]


def _small_json(path: Path) -> Any:
    data = _read_small(path)
    try:
        return json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OverlayError(f"{path.name} is not JSON: {error}") from error


def _read_small(path: Path) -> bytes:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_SMALL_BYTES + 1)
    except OSError as error:
        raise OverlayError(f"cannot read {path.as_posix()}: {error.strerror}") from error
    if len(data) > MAX_SMALL_BYTES:
        raise OverlayError(f"{path.name} is larger than {MAX_SMALL_BYTES} bytes")
    return data


def _revision(document: Mapping[str, Any], key: str, where: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not _REVISION.fullmatch(value):
        raise OverlayError(f"{where}: {key} must be a full commit hash")
    return value


def _checked_digest(native: Path, checksum: Path) -> str:
    """The SHA-256 of ``native``, if ``checksum`` names it; the file's size is bounded."""
    match = re.fullmatch(rb"([0-9a-f]{64}) [ *]native\.jsonl\n?", _read_small(checksum))
    if match is None:
        raise OverlayError(f"{CHECKSUM} must hold one SHA-256 line for {NATIVE}")
    digest = hashlib.sha256()
    size = 0
    try:
        with native.open("rb") as handle:
            while chunk := handle.read(1 << 20):
                size += len(chunk)
                if size > MAX_NATIVE_BYTES:
                    raise OverlayError(f"{NATIVE} is larger than {MAX_NATIVE_BYTES} bytes")
                digest.update(chunk)
    except OSError as error:
        raise OverlayError(f"cannot read {native.as_posix()}: {error.strerror}") from error
    if digest.hexdigest() != match.group(1).decode():
        raise OverlayError(f"{NATIVE} does not match the SHA-256 in {CHECKSUM}")
    return digest.hexdigest()


def _string(value: Any, what: str, line: int) -> str:
    if not isinstance(value, str) or not value:
        raise OverlayError(f"{NATIVE} line {line}: {what} must be a non-empty string")
    return value


def _targets(record: Mapping[str, Any], key: str, line: int, modules: dict[str, str]) -> set[str]:
    """The Mathlib declarations one reference list names; ``modules`` gains their modules."""
    references = record.get(key)
    if not isinstance(references, list):
        raise OverlayError(f"{NATIVE} line {line}: {key} must be a list")
    found: set[str] = set()
    for reference in references:
        if not isinstance(reference, dict):
            raise OverlayError(f"{NATIVE} line {line}: each of {key} must be an object")
        name = _string(reference.get("id"), f"{key} id", line)
        module = _string(reference.get("module"), f"{key} module", line)
        if module.split(".", 1)[0] != TARGET_ROOT:
            continue
        if modules.setdefault(name, module) != module:
            raise OverlayError(f"{NATIVE} line {line}: {name} is placed in two modules")
        found.add(name)
    return found


def read_native(
    directory: Path, *, source: str = DEFAULT_SOURCE, library: str = DEFAULT_LIBRARY
) -> Overlay:
    """The overlay of City's metadata in ``directory``, an extracted copy of the artifact,
    pinned to ``source`` and lifting rows of ``library``. Raises :class:`OverlayError`."""
    provenance = _small_json(directory / PROVENANCE)
    if not isinstance(provenance, dict):
        raise OverlayError(f"{PROVENANCE} must be a JSON object")
    physlib = _revision(provenance, "physlibRevision", PROVENANCE)
    mathlib = _revision(provenance, "mathlibRevision", PROVENANCE)
    extractor = _revision(provenance, "extractorRevision", PROVENANCE)
    native = directory / NATIVE
    digest = _checked_digest(native, directory / CHECKSUM)
    counts: Counter[tuple[str, str, int]] = Counter()
    modules: dict[str, str] = {}
    seen: set[str] = set()
    with native.open("rb") as handle:
        for line, raw in enumerate(iter(lambda: handle.readline(MAX_LINE_BYTES + 1), b""), 1):
            if len(raw) > MAX_LINE_BYTES:
                raise OverlayError(f"{NATIVE} line {line} is longer than {MAX_LINE_BYTES} bytes")
            try:
                record = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise OverlayError(f"{NATIVE} line {line} is not JSON: {error}") from error
            if not isinstance(record, dict):
                raise OverlayError(f"{NATIVE} line {line} must be a JSON object")
            name = _string(record.get("id"), "id", line)
            root = _string(record.get("module"), "module", line).split(".", 1)[0]
            if root not in ROOTS:
                raise OverlayError(f"{NATIVE} line {line}: {root} is not one of {', '.join(ROOTS)}")
            if name in seen:
                raise OverlayError(f"{NATIVE} line {line}: {name} is listed twice")
            seen.add(name)
            by_type = _targets(record, "typeReferences", line, modules)
            by_value = _targets(record, "valueReferences", line, modules)
            for position, targets in enumerate((by_type | by_value, by_type, by_value)):
                for target in targets:
                    counts[target, root, position] += 1
    declarations = {
        name: Uses(
            modules[name],
            {
                root: (counts[name, root, 0], counts[name, root, 1], counts[name, root, 2])
                for root in ROOTS
                if counts[name, root, 0]
            },
        )
        for name in sorted(modules)
    }
    return Overlay(source, library, physlib, mathlib, extractor, digest, declarations)


def overlay_json(overlay: Overlay) -> dict[str, Any]:
    """The overlay as a JSON document."""
    return {
        "kind": OVERLAY_KIND,
        "version": OVERLAY_VERSION,
        "source": overlay.source,
        "library": overlay.library,
        "physlib": overlay.physlib,
        "mathlib": overlay.mathlib,
        "extractor": overlay.extractor,
        "native_sha256": overlay.native_sha256,
        "kinds": list(KINDS),
        "declarations": {
            name: {"module": uses.module, "uses": {r: list(c) for r, c in uses.counts.items()}}
            for name, uses in overlay.declarations.items()
        },
    }


def save_overlay(overlay: Overlay, path: Path) -> None:
    """Write the overlay to ``path``, the same bytes for the same overlay."""
    text = json.dumps(overlay_json(overlay), sort_keys=True, separators=(",", ":"))
    try:
        path.write_text(text + "\n", encoding="utf-8")
    except OSError as error:
        raise OverlayError(f"cannot write {path.as_posix()}: {error.strerror}") from error


def _uses(name: str, entry: Any) -> Uses:
    where = f"overlay declaration {name}"
    if not isinstance(entry, dict) or set(entry) != {"module", "uses"}:
        raise OverlayError(f"{where} must hold exactly module and uses")
    module, uses = entry["module"], entry["uses"]
    if not isinstance(module, str) or not module or not isinstance(uses, dict) or not uses:
        raise OverlayError(f"{where} needs a module and at least one root's uses")
    counts: dict[str, tuple[int, int, int]] = {}
    for root, count in uses.items():
        if root not in ROOTS:
            raise OverlayError(f"{where}: {root} is not one of {', '.join(ROOTS)}")
        if (
            not isinstance(count, list)
            or len(count) != len(KINDS)
            or not all(type(n) is int and n >= 0 for n in count)
            or count[0] < 1
            or not max(count[1], count[2]) <= count[0] <= count[1] + count[2]
        ):
            raise OverlayError(f"{where}: {root}'s uses must be consistent counts")
        counts[root] = (count[0], count[1], count[2])
    return Uses(module, counts)


def load_overlay(path: Path) -> Overlay:
    """The overlay that :func:`save_overlay` wrote to ``path``. Raises :class:`OverlayError`."""
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_OVERLAY_BYTES + 1)
    except OSError as error:
        raise OverlayError(f"cannot read {path.as_posix()}: {error.strerror}") from error
    if len(data) > MAX_OVERLAY_BYTES:
        raise OverlayError(f"{path.as_posix()} is larger than {MAX_OVERLAY_BYTES} bytes")
    try:
        document = json.loads(data)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OverlayError(f"{path.as_posix()} is not JSON: {error}") from error
    keys = {"kind", "version", "source", "library", "physlib", "mathlib", "extractor"}
    keys |= {"native_sha256", "kinds", "declarations"}
    if not isinstance(document, dict) or set(document) != keys:
        raise OverlayError(f"{path.as_posix()} is not an overlay from physrag overlay")
    if (document["kind"], document["version"], document["kinds"]) != (
        OVERLAY_KIND,
        OVERLAY_VERSION,
        list(KINDS),
    ):
        raise OverlayError(f"{path.as_posix()} is not a version {OVERLAY_VERSION} overlay")
    for key in ("source", "library"):
        if not isinstance(document[key], str) or not document[key]:
            raise OverlayError(f"overlay {key} must be a non-empty string")
    digest = document["native_sha256"]
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise OverlayError("overlay native_sha256 must be a SHA-256")
    declarations = document["declarations"]
    if not isinstance(declarations, dict):
        raise OverlayError("overlay declarations must be an object")
    return Overlay(
        document["source"],
        document["library"],
        _revision(document, "physlib", "overlay"),
        _revision(document, "mathlib", "overlay"),
        _revision(document, "extractor", "overlay"),
        digest,
        {name: _uses(name, entry) for name, entry in declarations.items()},
    )


def overlay_summary(overlay: Overlay) -> dict[str, Any]:
    """What a quality report records of the overlay it was measured with."""
    return {
        "source": overlay.source,
        "library": overlay.library,
        "physlib": overlay.physlib,
        "mathlib": overlay.mathlib,
        "extractor": overlay.extractor,
        "native_sha256": overlay.native_sha256,
        "declarations": len(overlay.declarations),
        "weight": WEIGHT,
        "uses_cap": USES_CAP,
    }


def lift(uses: int) -> float:
    """The prior of a declaration that ``uses`` declarations refer to: at most :data:`WEIGHT`."""
    return WEIGHT * min(1.0, math.log1p(uses) / math.log1p(USES_CAP))


def overlay_prior(overlay: Overlay, lookup: Lookup) -> dict[int, float]:
    """The prior of each row of the overlay's library that the overlay names. The index must
    hold the overlay's source at the overlay's Physlib revision. Raises :class:`OverlayError`."""
    commits = {str(c["source"]): str(c["commit"]) for c in lookup.index.manifest["corpus"]}
    commit = commits.get(overlay.source)
    if commit is None:
        raise OverlayError(f"the index holds no source {overlay.source} to pin the overlay to")
    if commit != overlay.physlib:
        raise OverlayError(
            f"the overlay describes {overlay.source} at {overlay.physlib[:12]}, but the index "
            f"holds it at {commit[:12]}; build an overlay for that revision"
        )
    if overlay.library not in {library.id for library in lookup.order.libraries}:
        raise OverlayError(f"the lookup order has no library {overlay.library}")
    prior: dict[int, float] = {}
    for low, high in lookup.spans(overlay.library):
        for row in range(low, high):
            uses = overlay.declarations.get(str(lookup.index.rows[row][4]))
            if uses is not None:
                prior[row] = lift(uses.total)
    return prior
