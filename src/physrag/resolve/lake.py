"""Parse the Lake files that pin an environment: ``lean-toolchain``, ``lakefile.toml`` and
``lake-manifest.json`` (SPECIFICATION §4.2).

These are read as data. ``lakefile.lean`` is a Lean program, so it is never parsed here:
reading it means running it, which waits for the sandbox (SPECIFICATION §9.1).
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from typing import Any, Final

TOOLCHAIN_MAX_BYTES: Final = 256
LAKEFILE_MAX_BYTES: Final = 1024 * 1024
MANIFEST_MAX_BYTES: Final = 4 * 1024 * 1024
MAX_PACKAGES: Final = 512

_TOOLCHAIN: Final = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*:[A-Za-z0-9][A-Za-z0-9_.+-]*$"
)
_MANIFEST_VERSION: Final = re.compile(r"^1\.[0-9]+\.[0-9]+$")
_PACKAGE_NAME: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_.'-]{0,127}$")
# A Lean module name: dotted identifiers of letters, digits, _ ' ! ?, not starting with a
# digit. Escaped «names» are refused rather than guessed at.
_MODULE_NAME: Final = re.compile(r"[^\W\d][\w'!?]*(?:\.[^\W\d][\w'!?]*)*")
_MODULE_NAME_MAX: Final = 255
_COMMIT_SHA: Final = re.compile(r"^[0-9a-f]{40}$")
_RELATIVE_PATH: Final = re.compile(r"^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$")


class LakeFormatError(ValueError):
    """A Lake file is malformed or uses a feature PhysRAG does not accept."""


def _decode(data: bytes, what: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise LakeFormatError(f"{what} is not valid UTF-8") from None


def parse_toolchain(data: bytes) -> str:
    """The toolchain named by ``lean-toolchain``, e.g. ``leanprover/lean4:v4.36.0``."""
    lines = _decode(data, "lean-toolchain").strip().splitlines()
    if len(lines) != 1 or not _TOOLCHAIN.fullmatch(lines[0].strip()):
        raise LakeFormatError("lean-toolchain must be one line of the form owner/repo:version")
    return lines[0].strip()


def is_relative_path(path: str) -> bool:
    """A plain relative path inside the repository: no '.', '..', leading '/' or backslash."""
    return bool(_RELATIVE_PATH.fullmatch(path)) and all(
        part not in {".", ".."} for part in path.split("/")
    )


@dataclass(frozen=True, slots=True)
class Lakefile:
    """What ``lakefile.toml`` declares that resolution checks: the package and its libraries."""

    package: str
    libraries: tuple[str, ...]
    has_requires: bool


def _tables(document: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = document.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise LakeFormatError(f"lakefile.toml: [[{key}]] must be a list of tables")
    return value


def parse_lakefile_toml(data: bytes) -> Lakefile:
    try:
        document = tomllib.loads(_decode(data, "lakefile.toml"))
    except tomllib.TOMLDecodeError as error:
        raise LakeFormatError(f"lakefile.toml is not valid TOML: {error}") from None
    # Names are checked, not just present: they reach reports and terminals.
    name = document.get("name")
    if not isinstance(name, str) or not name:
        raise LakeFormatError("lakefile.toml: the package name is missing")
    if not _PACKAGE_NAME.fullmatch(name):
        raise LakeFormatError(f"lakefile.toml: package name {name!r} is not a Lake package name")
    libraries = []
    for library in _tables(document, "lean_lib"):
        library_name = library.get("name")
        if not isinstance(library_name, str) or not library_name:
            raise LakeFormatError("lakefile.toml: a [[lean_lib]] has no name")
        if len(library_name) > _MODULE_NAME_MAX or not _MODULE_NAME.fullmatch(library_name):
            raise LakeFormatError(
                f"lakefile.toml: [[lean_lib]] name {library_name!r} is not a Lean module name"
            )
        libraries.append(library_name)
    requires = _tables(document, "require")
    for require in requires:
        if "path" in require:
            raise LakeFormatError(
                f"lakefile.toml: requirement {require.get('name')!r} is a local path; "
                "only Git dependencies locked by commit are accepted"
            )
    return Lakefile(package=name, libraries=tuple(libraries), has_requires=bool(requires))


@dataclass(frozen=True, slots=True)
class LockedPackage:
    """One dependency from ``lake-manifest.json``, locked to a commit."""

    name: str
    url: str
    rev: str
    input_rev: str | None
    sub_dir: str | None
    scope: str
    inherited: bool


@dataclass(frozen=True, slots=True)
class Manifest:
    version: str
    packages: tuple[LockedPackage, ...]


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LakeFormatError(f"lake-manifest.json: duplicate key {key!r}")
        result[key] = value
    return result


def _optional_string(entry: dict[str, Any], key: str, where: str) -> str | None:
    value = entry.get(key)
    if value is not None and not isinstance(value, str):
        raise LakeFormatError(f"{where}: {key} must be a string or null")
    return value


def _package(entry: object, index: int) -> LockedPackage:
    where = f"lake-manifest.json: packages[{index}]"
    if not isinstance(entry, dict):
        raise LakeFormatError(f"{where} must be an object")
    name = entry.get("name")
    if not isinstance(name, str) or not _PACKAGE_NAME.fullmatch(name):
        raise LakeFormatError(f"{where}: name must be a Lake package name")
    where = f"lake-manifest.json: package {name!r}"
    if entry.get("type") != "git":
        raise LakeFormatError(
            f"{where} has type {entry.get('type')!r}; "
            "only Git dependencies locked by commit are accepted"
        )
    url, rev = entry.get("url"), entry.get("rev")
    if not isinstance(url, str) or not url:
        raise LakeFormatError(f"{where}: url must be a non-empty string")
    if not isinstance(rev, str) or not _COMMIT_SHA.fullmatch(rev):
        raise LakeFormatError(f"{where}: rev must be a full commit SHA")
    sub_dir = _optional_string(entry, "subDir", where)
    if sub_dir is not None and not is_relative_path(sub_dir):
        raise LakeFormatError(f"{where}: subDir must be a plain relative path")
    scope = entry.get("scope", "")
    inherited = entry.get("inherited", False)
    if not isinstance(scope, str) or not isinstance(inherited, bool):
        raise LakeFormatError(f"{where}: scope must be a string and inherited a boolean")
    return LockedPackage(
        name=name,
        url=url,
        rev=rev,
        input_rev=_optional_string(entry, "inputRev", where),
        sub_dir=sub_dir,
        scope=scope,
        inherited=inherited,
    )


def parse_manifest(data: bytes) -> Manifest:
    """The locked dependency closure. Lake lists transitive packages here too (``inherited``)."""
    try:
        document = json.loads(
            _decode(data, "lake-manifest.json"), object_pairs_hook=_reject_duplicate_keys
        )
    except json.JSONDecodeError as error:
        raise LakeFormatError(f"lake-manifest.json is not valid JSON: {error}") from None
    if not isinstance(document, dict):
        raise LakeFormatError("lake-manifest.json must be an object")
    version = document.get("version")
    if not isinstance(version, str) or not _MANIFEST_VERSION.fullmatch(version):
        raise LakeFormatError(
            f"lake-manifest.json version {version!r} is not supported; expected 1.x.y"
        )
    entries = document.get("packages")
    if not isinstance(entries, list):
        raise LakeFormatError("lake-manifest.json: packages must be a list")
    if len(entries) > MAX_PACKAGES:
        raise LakeFormatError(f"lake-manifest.json lists more than {MAX_PACKAGES} packages")
    packages = tuple(_package(entry, index) for index, entry in enumerate(entries))
    seen: set[str] = set()
    for package in packages:
        if package.name in seen:
            raise LakeFormatError(f"lake-manifest.json lists package {package.name!r} twice")
        seen.add(package.name)
    return Manifest(version=version, packages=packages)
