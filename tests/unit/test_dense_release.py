"""``physrag dense package``: the live index, its tag and its notes, ready for the scheduled
rebuild's publish job (ADR 0005, decision 4; threat model T15)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from physrag.api.cli import build_parser, dense_command
from physrag.dense import release
from physrag.dense.index import MANIFEST, DenseIndex, DenseIndexError
from physrag.dense.models import MODELS
from physrag.dense.release import ASSETS, NOTES, TAG, PackageError, package
from physrag.dense.store import IndexStore
from physrag.registry.loader import load_registry
from support.dense import EXAMPLE_URL, SECOND_URL
from support.lookup import FIRST, World, live_store, make_world


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("release"))


def never(_: DenseIndex) -> None:
    pass


def manifest(world: World) -> dict[str, Any]:
    document = json.loads((world.index / MANIFEST).read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def test_the_live_index_is_packaged_with_its_tag_and_notes(world: World, tmp_path: Path) -> None:
    store = live_store(world, tmp_path / "store")
    checked: list[Path] = []
    out = tmp_path / "release"

    packed = package(
        store,
        load_registry(world.config).sources,
        out,
        check=lambda index: checked.append(index.path),
    )

    document = manifest(world)
    assert checked == [store.root / FIRST]
    assert (packed.tag, packed.path, packed.count) == (f"index-{FIRST}", out, document["count"])
    assert (out / TAG).read_bytes() == f"index-{FIRST}\n".encode()
    names = sorted(path.name for path in (out / ASSETS).iterdir())
    assert names == sorted([MANIFEST, *document["files"]])
    for name in names:
        assert (out / ASSETS / name).read_bytes() == (world.index / name).read_bytes()
    assert packed.size == sum((world.index / name).stat().st_size for name in names)
    commits = {corpus["source"]: corpus["commit"] for corpus in document["corpus"]}
    text = (out / NOTES).read_text(encoding="utf-8")
    assert f"| example | {EXAMPLE_URL} | `{commits['example']}` | Apache-2.0 |" in text
    assert f"| second | {SECOND_URL} | `{commits['second']}` | Apache-2.0 |" in text
    assert f"{document['count']:,} rows, embedded with `{world.model.id}`" in text
    assert f"physrag dense download --store runs/lookup --release index-{FIRST}" in text
    assert document["digest"] in text


def test_an_index_that_cannot_be_released_is_not_packaged(world: World, tmp_path: Path) -> None:
    registered = load_registry(world.config).sources
    empty = IndexStore(tmp_path / "empty")
    with pytest.raises(PackageError, match="has no live index"):
        package(empty, registered, tmp_path / "out", check=never)

    store = live_store(world, tmp_path / "store")

    def refuse(index: DenseIndex) -> None:
        raise DenseIndexError(f"{index.path.name} does not fit")

    with pytest.raises(DenseIndexError, match="does not fit"):
        package(store, registered, tmp_path / "out", check=refuse)
    only = [source for source in registered if source.id == "example"]
    with pytest.raises(PackageError, match="'second' is not in the registry, so the licence"):
        package(store, only, tmp_path / "out", check=never)
    assert not (tmp_path / "out").exists()

    (tmp_path / "out").mkdir()
    with pytest.raises(PackageError, match="already exists"):
        package(store, registered, tmp_path / "out", check=never)
    assert list((tmp_path / "out").iterdir()) == []


@pytest.mark.parametrize("commit", ["abc123", "A" * 40, None])
def test_a_source_needs_a_full_commit(world: World, commit: object) -> None:
    document = {"corpus": [{"source": "example", "commit": commit}]}
    with pytest.raises(PackageError, match="gives no full commit for example"):
        release._sources(document, load_registry(world.config).sources)


def run(world: World, *argv: str) -> tuple[int, str]:
    arguments = ["dense", "package", "--config", str(world.config), "--order", str(world.order)]
    out = io.StringIO()
    return dense_command(build_parser().parse_args([*arguments, *argv]), out), out.getvalue()


def test_the_command_packages_the_live_index(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = live_store(world, tmp_path / "store")
    out = tmp_path / "release"

    # The tiny model is not pinned here, so the index's model is unknown.
    code, output = run(world, "--store", str(store.root), "--out", str(out))
    assert code == 1
    assert output.endswith("was built with a model this version lacks\n")
    assert not out.exists()

    monkeypatch.setitem(MODELS, world.model.id, world.model)
    code, output = run(world, "--store", str(store.root), "--out", str(out))
    assert code == 0, output
    assert output.startswith(f"Packaged index-{FIRST} into {out.as_posix()}: ")
    assert output.endswith(" MB.\n")

    code, output = run(world, "--store", str(store.root), "--out", str(out))
    assert (code, output) == (1, f"error: {out.as_posix()} already exists\n")


def test_the_command_reports_a_bad_registry(tmp_path: Path) -> None:
    broken = tmp_path / "broken.yaml"
    broken.write_text("schema_version: 99\n", encoding="utf-8")
    arguments = ["dense", "package", "--store", str(tmp_path / "store"), "--out", "x"]
    out = io.StringIO()
    code = dense_command(build_parser().parse_args([*arguments, "--config", str(broken)]), out)
    assert code != 0
    assert broken.as_posix() in out.getvalue()
