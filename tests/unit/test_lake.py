from __future__ import annotations

import json

import pytest

from physrag.resolve.lake import (
    MAX_PACKAGES,
    LakeFormatError,
    is_relative_path,
    parse_lakefile_toml,
    parse_manifest,
    parse_toolchain,
)
from support.git_remote import locked, manifest

SHA = "fc4f59e577feb1a4956671bc04ac18aaaf8cd842"

# lean-toolchain


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"leanprover/lean4:v4.36.0\n", "leanprover/lean4:v4.36.0"),
        (b"leanprover/lean4:v4.37.0-rc2", "leanprover/lean4:v4.37.0-rc2"),
        (b"  leanprover/lean4:nightly-2026-12-01\r\n", "leanprover/lean4:nightly-2026-12-01"),
    ],
)
def test_toolchains_are_read(data: bytes, expected: str) -> None:
    assert parse_toolchain(data) == expected


@pytest.mark.parametrize(
    "data",
    [b"", b"leanprover/lean4:v4.36.0\nextra\n", b"v4.36.0", b"lean4:v4 rc", b"\xff\xfe"],
)
def test_malformed_toolchains_are_rejected(data: bytes) -> None:
    with pytest.raises(LakeFormatError):
        parse_toolchain(data)


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        ("Physlib", True),
        ("projects/lean", True),
        ("../outside", False),
        ("a/./b", False),
        ("/abs", False),
        ("a\\b", False),
        ("", False),
        ("lib\n", False),
    ],
)
def test_relative_paths(path: str, ok: bool) -> None:
    assert is_relative_path(path) is ok


# lakefile.toml

PHYSLIB_LIKE = b"""
name = "Physlib"
defaultTargets = ["Physlib", "QuantumInfo"]

[[require]]
name = "mathlib"
git = "https://github.com/leanprover-community/mathlib4.git"
rev = "v4.36.0"

[[lean_lib]]
name = "Physlib"

[[lean_lib]]
name = "QuantumInfo"

[[lean_exe]]
name = "stats"
"""


def test_lakefile_declares_package_and_libraries() -> None:
    lakefile = parse_lakefile_toml(PHYSLIB_LIKE)
    assert lakefile.package == "Physlib"
    assert lakefile.libraries == ("Physlib", "QuantumInfo")
    assert lakefile.has_requires


def test_lakefile_without_dependencies() -> None:
    assert not parse_lakefile_toml(b'name = "Solo"\n[[lean_lib]]\nname = "Solo"\n').has_requires


def test_library_names_may_be_any_lean_module_name() -> None:
    data = 'name = "Solo"\n[[lean_lib]]\nname = "Physik.Größe\'"\n'.encode()
    assert parse_lakefile_toml(data).libraries == ("Physik.Größe'",)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"name = ", "not valid TOML"),
        (b"[[lean_lib]]\nname = 'X'\n", "package name is missing"),
        (b"name = 'X'\n[[lean_lib]]\nroots = ['X']\n", "has no name"),
        (b"name = 'X'\nlean_lib = 'X'\n", "must be a list of tables"),
        (b"name = 'X'\n[[require]]\nname = 'dep'\npath = '../dep'\n", "local path"),
        (b"\xff", "not valid UTF-8"),
        # Names reach terminals: no escape sequences, line breaks or invented syntax.
        (b'name = "X\\u001b[2J"\n', "not a Lake package name"),
        (b'name = "X\\n"\n', "not a Lake package name"),
        (b'name = "X"\n[[lean_lib]]\nname = "A\\nok: resolved"\n', "not a Lean module name"),
        (b'name = "X"\n[[lean_lib]]\nname = "A.1b"\n', "not a Lean module name"),
        (b'name = "X"\n[[lean_lib]]\nname = "\\u00abescaped\\u00bb"\n', "not a Lean module name"),
        (b'name = "X"\n[[lean_lib]]\nname = "' + b"A" * 256 + b'"\n', "not a Lean module name"),
    ],
)
def test_malformed_lakefiles_are_rejected(data: bytes, message: str) -> None:
    with pytest.raises(LakeFormatError, match=message):
        parse_lakefile_toml(data)


# lake-manifest.json


def test_manifest_lists_locked_packages() -> None:
    data = manifest(
        [
            locked("mathlib", "https://github.com/leanprover-community/mathlib4.git", SHA),
            locked(
                "batteries",
                "https://github.com/leanprover-community/batteries",
                "a" * 40,
                inherited=True,
                scope="leanprover-community",
                inputRev=None,
                subDir="lib",
            ),
        ]
    ).encode()
    parsed = parse_manifest(data)
    assert parsed.version == "1.3.0"
    mathlib, batteries = parsed.packages
    assert (mathlib.name, mathlib.rev, mathlib.input_rev, mathlib.inherited) == (
        "mathlib",
        SHA,
        "main",
        False,
    )
    assert (batteries.scope, batteries.input_rev, batteries.sub_dir, batteries.inherited) == (
        "leanprover-community",
        None,
        "lib",
        True,
    )


def _broken(**changes: object) -> bytes:
    entry = locked("dep", "https://github.com/example/Dep", SHA)
    entry.update(changes)
    return manifest([entry]).encode()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"{", "not valid JSON"),
        (b"\xff", "not valid UTF-8"),
        (b"[]", "must be an object"),
        (manifest([], version="7").encode(), "not supported"),
        (json.dumps({"version": 7, "packages": []}).encode(), "not supported"),
        (manifest([], version="2.0.0").encode(), "not supported"),
        (json.dumps({"version": "1.1.0", "packages": {}}).encode(), "packages must be a list"),
        (b'{"version": "1.1.0", "version": "1.2.0", "packages": []}', "duplicate key"),
        (json.dumps({"version": "1.1.0", "packages": [1]}).encode(), "must be an object"),
        (_broken(name="bad/name"), "Lake package name"),
        # Python's $ also matches before a final newline; whole-string matching refuses these.
        (_broken(name="dep\n"), "Lake package name"),
        (_broken(rev=SHA + "\n"), "full commit SHA"),
        (_broken(subDir="lib\n"), "subDir must be"),
        (manifest([], version="1.1.0\n").encode(), "not supported"),
        (_broken(type="path", dir="../outside"), "type 'path'"),
        (_broken(url=""), "url must be"),
        (_broken(rev="main"), "full commit SHA"),
        (_broken(subDir="../up"), "subDir must be"),
        (_broken(subDir=3), "subDir must be a string"),
        (_broken(scope=None), "scope must be a string"),
        (_broken(inherited="yes"), "inherited a boolean"),
        (
            manifest([locked("dep", "https://github.com/a/b", SHA)] * 2).encode(),
            "lists package 'dep' twice",
        ),
    ],
)
def test_malformed_manifests_are_rejected(data: bytes, message: str) -> None:
    with pytest.raises(LakeFormatError, match=message):
        parse_manifest(data)


def test_manifest_package_count_is_capped() -> None:
    packages = [
        locked(f"p{index}", "https://github.com/a/b", SHA) for index in range(MAX_PACKAGES + 1)
    ]
    with pytest.raises(LakeFormatError, match="more than"):
        parse_manifest(manifest(packages).encode())
