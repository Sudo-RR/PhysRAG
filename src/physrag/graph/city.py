"""Reading a Physlib City graph bundle with City's own streaming reader.

A frozen City release holds ``bundle.json`` and one directory per library, each with a
``declarations.json`` manifest, checksummed shards and ``sdk/physrag_artifacts.py``: City's
reader, standard library only. PhysRAG reuses that reader rather than writing its own, but
runs it only if its SHA-256 is one that was reviewed (:data:`REVIEWED_READERS`). The reader
checks every shard's checksum, provenance, module coverage and totals before and after
yielding it; everything it yields is still untrusted data, which the importer checks field by
field and bounds in size.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any, Final, cast

REVIEWED_READERS: Final = frozenset(
    {
        # City commit 96f955ea012f (the frozen v1 release, 10 December 2026).
        "8dd3e8d312d1eb1ef97162bffdc55e3c58b16e7e5f14e2c3dcb1fcd7ee086e72",
    }
)
"""SHA-256 of each version of City's ``physrag_artifacts.py`` that was read before use."""
READER: Final = "sdk/physrag_artifacts.py"
MAX_BUNDLE_BYTES: Final = 8 << 20
MAX_READER_BYTES: Final = 1 << 20
MAX_LIBRARIES: Final = 16


class CityError(ValueError):
    """A City bundle that is missing, malformed, unreviewed or inconsistent."""


@dataclass(frozen=True)
class Library:
    """One library of a bundle, as ``bundle.json`` describes it."""

    source: str
    revision: str
    environment_id: str
    toolchain: str
    manifest: Path
    manifest_sha256: str
    dependency_mathlib: Mapping[str, Any] | None


@dataclass(frozen=True)
class Bundle:
    """A checked bundle: its libraries, its compatibility mode and City's reader."""

    path: Path
    sha256: str
    mode: str
    libraries: tuple[Library, ...]
    reader: ModuleType

    def shards(self, library: Library) -> Iterator[Mapping[str, Any]]:
        """Each shard of a library, after City's reader has checked it. Exhausting the
        iterator checks the totals and the module coverage."""
        iterate = self.reader.iter_shards
        for shard in iterate(library.manifest, revision=library.revision):
            if not isinstance(shard, dict):
                raise CityError(f"{library.source}: a shard is not an object")
            yield shard


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inside(root: Path, relative: object) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise CityError("bundle.json names a file with an invalid path")
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts:
        raise CityError(f"bundle.json names a file outside its directory: {relative!r}")
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise CityError(f"bundle.json names a file outside its directory: {relative!r}")
    return target


def load_reader(path: Path) -> ModuleType:
    """Import City's reader from ``path``, only if its bytes are a reviewed version."""
    if not path.is_file():
        raise CityError(f"City's reader is missing: {path.as_posix()}")
    if path.stat().st_size > MAX_READER_BYTES:
        raise CityError("City's reader is larger than any reviewed version")
    found = _sha256(path)
    if found not in REVIEWED_READERS:
        raise CityError(
            f"City's reader {path.as_posix()} has SHA-256 {found}, which was not reviewed; "
            "read it, then add its hash to physrag.graph.city.REVIEWED_READERS"
        )
    spec = importlib.util.spec_from_file_location(f"physrag_city_reader_{found[:16]}", path)
    if spec is None or spec.loader is None:  # pragma: no cover - a .py file always has one
        raise CityError(f"cannot import {path.as_posix()}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("open_bundle", "iter_shards", "ArtifactError"):
        if not hasattr(module, name):  # pragma: no cover - fixed by the reviewed hash
            raise CityError(f"City's reader has no {name}")
    return module


def open_bundle(path: Path) -> Bundle:
    """Check ``bundle.json`` and its libraries with City's reader, which verifies each
    manifest's checksum and environment identity. Every library must carry the same reviewed
    reader."""
    path = path.resolve()
    if not path.is_file():
        raise CityError(f"no bundle at {path.as_posix()}")
    if path.stat().st_size > MAX_BUNDLE_BYTES:
        raise CityError("bundle.json is too large")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CityError(f"bundle.json is not JSON: {error}") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("libraries"), dict):
        raise CityError("bundle.json has no libraries")
    entries = cast(dict[str, Any], raw["libraries"])
    sources = sorted(entries)
    if not 0 < len(sources) <= MAX_LIBRARIES:
        raise CityError(f"bundle.json must hold 1 to {MAX_LIBRARIES} libraries")
    readers = []
    for source in sources:
        entry = entries[source]
        if not isinstance(entry, dict):
            raise CityError(f"bundle.json: {source} is not an object")
        manifest = _inside(path.parent, entry.get("manifest"))
        readers.append(manifest.parent / READER)
    hashes = {_sha256(reader) if reader.is_file() else "" for reader in readers}
    if len(hashes) != 1:
        raise CityError("the libraries of the bundle carry different readers")
    reader = load_reader(readers[0])
    try:
        checked = reader.open_bundle(path)
    except (reader.ArtifactError, KeyError, TypeError, OSError) as error:
        raise CityError(f"City's reader rejected the bundle: {error}") from None
    libraries = []
    for source in sources:
        entry = checked["libraries"][source]
        manifest = _inside(path.parent, entry["manifest"])
        loaded = reader.load_manifest(manifest, revision=entry["revision"])["source"]
        dependency = loaded.get("dependencyMathlib")
        libraries.append(
            Library(
                source=source,
                revision=str(entry["revision"]),
                environment_id=str(entry["environmentId"]),
                toolchain=str(loaded["toolchain"]),
                manifest=manifest,
                manifest_sha256=str(entry["sha256"]),
                dependency_mathlib=dependency if isinstance(dependency, dict) else None,
            )
        )
    mode = str(checked["compatibility"]["mode"])
    return Bundle(path, _sha256(path), mode, tuple(libraries), reader)
