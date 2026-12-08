from __future__ import annotations

import io
import json
import math
import shutil
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
import yaml

import physrag.lookup
from physrag.api.cli import build_parser, lookup_command, main
from physrag.dense import commands as dense_commands
from physrag.dense.embed import Embedder, Vectors
from physrag.dense.index import DenseIndex, Hit, build
from physrag.dense.models import MODELS, EmbeddingModel
from physrag.dense.store import IndexStore
from physrag.lookup.engine import (
    CANDIDATES,
    NAMESPACE_BOOST,
    NAMESPACE_PARTS,
    Found,
    Lookup,
    LookupFailed,
    namespace_first,
)
from physrag.lookup.order import Library, LibraryRoot, LookupOrder
from physrag.registry.loader import parse_registry
from physrag.registry.models import Source
from physrag.registry.urls import comparable_url
from physrag.resolve.git import RemoteCache
from support.benchmark import registry_document, source_entry
from support.dense import MECHANICS, TWINS, tiny_embedder, write_model_files
from support.git_remote import LocalRemote

LIB_URL = "https://github.com/example/Lib.git"
MATHS_URL = "https://github.com/example/Maths.git"
FAR_URL = "https://github.com/example/Far.git"
ENERGY = "/-- The energy and momentum of a particle. -/\ndef energyMomentum (p : Nat) : Nat := p\n"
INNER = """\
namespace Mechanics

/-- The inner product on a Hilbert space. -/
def inner (x y : Nat) : Nat := x * y

end Mechanics
"""
FILES = {
    "lib": {
        "Core/Mechanics.lean": MECHANICS,
        "Extra/Twins.lean": TWINS,
        "Zeta/Energy.lean": ENERGY,
    },
    "maths": {"Maths/Inner.lean": INNER},
    "far": {"Far/Notes.lean": "-- Nothing declared here.\n"},
}
HIT_FIELDS = {"rank", "library", "source", "commit", "path", "line", "kind", "name", "score"}
LIB_ROOTS = [
    {"module": "Core", "tier": "reviewed"},
    {"module": "Extra", "tier": "alpha"},
    {"module": "Zeta", "tier": "reviewed"},
]
ORDER = {
    "schema_version": 1,
    "libraries": [
        {
            "id": "core",
            "name": "Core",
            "roots": [{"source": "lib", "module": "Core"}, {"source": "lib", "module": "Zeta"}],
        },
        {"id": "extra", "name": "Extra", "roots": [{"source": "lib", "module": "Extra"}]},
        {"id": "maths", "name": "Maths", "roots": [{"source": "maths", "module": "Maths"}]},
        {"id": "far", "name": "Far Away", "roots": [{"source": "far", "module": "Far"}]},
    ],
    "mathematics_first": "maths",
    "per_library": 2,
}


@dataclass
class World:
    """Three indexed sources, one of which declares nothing. Library ``core`` holds two
    roots of ``lib``, with ``extra``'s root between them."""

    root: Path
    heads: dict[str, str]
    model: EmbeddingModel
    sources: tuple[Source, ...]
    config: Path
    order: Path
    index: Path

    def build(self, name: str, **options: Any) -> Path:
        cache = RemoteCache(
            self.root / "snapshots",
            protocols=("file",),
            url_map={
                comparable_url(LIB_URL): (self.root / "lib").as_uri(),
                comparable_url(MATHS_URL): (self.root / "maths").as_uri(),
                comparable_url(FAR_URL): (self.root / "far").as_uri(),
            },
            partial=False,
        )
        path = self.root / name
        build(tiny_embedder(self.model), self.sources, cache, path, **options)
        return path


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    root = tmp_path_factory.mktemp("lookup")
    heads: dict[str, str] = {}
    for source_id, files in FILES.items():
        remote = LocalRemote(root / source_id)
        heads[source_id] = remote.commit(dict(files))
    document = registry_document(
        source_entry("lib", LIB_URL, "Core", roots=LIB_ROOTS),
        source_entry("maths", MATHS_URL, "Maths"),
        source_entry("far", FAR_URL, "Far"),
    )
    config = root / "sources.yaml"
    config.write_text(yaml.safe_dump(document), encoding="utf-8")
    order = root / "lookup.yaml"
    order.write_text(yaml.safe_dump(ORDER), encoding="utf-8")
    model = write_model_files(root / "pinned")
    sources = parse_registry(yaml.safe_dump(document)).sources
    world = World(root, heads, model, sources, config, order, root / "unset")
    world.index = world.build("index")
    return world


class Runner:
    """``physrag lookup`` against the world, with the tiny model registered."""

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        self.world = world
        self.loaded: list[tuple[str, int, int, int | None]] = []
        monkeypatch.setitem(MODELS, world.model.id, world.model)

        def load(
            model: EmbeddingModel,
            models_dir: Path,
            max_tokens: int,
            batch_size: int,
            threads: int | None,
        ) -> Embedder:
            assert models_dir == world.root / "cache" / "models"
            self.loaded.append((model.id, max_tokens, batch_size, threads))
            return tiny_embedder(model, max_tokens=max_tokens, batch_size=batch_size)

        monkeypatch.setattr(dense_commands, "load_embedder", load)

    def arguments(self, text: str, *extra: str, index: Path | None = None) -> list[str]:
        world = self.world
        return [
            "lookup",
            text,
            "--index",
            str(index or world.index),
            "--config",
            str(world.config),
            "--order",
            str(world.order),
            "--cache-dir",
            str(world.root / "cache"),
            *extra,
        ]

    def run(self, text: str, *extra: str, index: Path | None = None) -> tuple[int, str]:
        out = io.StringIO()
        args = build_parser().parse_args(self.arguments(text, *extra, index=index))
        return lookup_command(args, out), out.getvalue()

    def answer(self, text: str, *extra: str) -> dict[str, Any]:
        code, output = self.run(text, "--json", *extra)
        assert code == 0, output
        return dict(json.loads(output))


@pytest.fixture
def lookup(world: World, monkeypatch: pytest.MonkeyPatch) -> Runner:
    return Runner(world, monkeypatch)


def groups(answer: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    return {
        group["library"]: [(hit["name"], hit["path"]) for hit in group["hits"]]
        for group in answer["groups"]
    }


def test_words_search_every_library_in_order(lookup: Runner, world: World) -> None:
    answer = lookup.answer("Poisson bracket")
    assert (answer["mode"], answer["mathematics"], answer["per_library"]) == ("words", False, 2)
    assert [group["library"] for group in answer["groups"]] == ["core", "extra", "maths", "far"]
    core, extra, maths, far = answer["groups"]
    assert core["hits"][0]["name"] == "Mechanics.poissonBracket"
    assert [len(group["hits"]) for group in answer["groups"]] == [2, 2, 1, 0]
    assert core["sources"] == [{"source": "lib", "commit": world.heads["lib"]}]
    assert maths["sources"] == [{"source": "maths", "commit": world.heads["maths"]}]
    assert (far["name"], far["indexed"], far["sources"]) == ("Far Away", False, [])
    assert extra["indexed"]
    manifest = DenseIndex(world.index).manifest
    assert answer["index"] == {
        "digest": manifest["digest"],
        "model": "tiny-test",
        "count": 7,
        "sample": None,
    }
    assert lookup.loaded == [("tiny-test", 64, 1, None)]


def test_every_hit_names_its_library_and_commit_and_points_at_a_declaration(
    lookup: Runner, world: World
) -> None:
    for text in ("Poisson bracket", "Mechanics.inner", "energy momentum"):
        for group in lookup.answer(text, "-k", "50")["groups"]:
            for rank, hit in enumerate(group["hits"], start=1):
                # Names, kinds and places only: never doc comments or statements.
                assert set(hit) == HIT_FIELDS
                assert (hit["rank"], hit["library"]) == (rank, group["library"])
                assert hit["commit"] == world.heads[hit["source"]]
                line = FILES[hit["source"]][hit["path"]].split("\n")[hit["line"] - 1]
                assert hit["name"].rsplit(".", 1)[-1] in line
                assert hit["kind"] in line


def test_a_library_can_hold_several_roots(lookup: Runner) -> None:
    found = groups(lookup.answer("energy momentum"))
    assert found["core"][0] == ("energyMomentum", "Zeta/Energy.lean")
    assert found["core"][1][1] == "Core/Mechanics.lean"
    assert {path for _, path in found["extra"]} == {"Extra/Twins.lean"}
    everything = groups(lookup.answer("energy momentum", "-k", "50"))
    assert len(everything["core"]) == 4
    assert len(everything["extra"]) == 2


def test_an_exact_name_answers_at_once_from_every_library_that_has_it(
    lookup: Runner, world: World
) -> None:
    code, output = lookup.run("Mechanics.inner")
    assert code == 0, output
    assert output.splitlines() == [
        "Exact name Mechanics.inner, found in 2 library(ies).",
        "",
        f"Core  lib@{world.heads['lib'][:12]}",
        "   1  def Mechanics.inner  Core/Mechanics.lean:7",
        "",
        f"Maths  maths@{world.heads['maths'][:12]}",
        "   1  def Mechanics.inner  Maths/Inner.lean:4",
    ]
    answer = lookup.answer("  Mechanics.inner\n")
    assert (answer["mode"], answer["query"]) == ("exact", "Mechanics.inner")
    assert [hit["score"] for group in answer["groups"] for hit in group["hits"]] == [None, None]
    assert groups(answer)["extra"] == []
    # The model is never loaded for an exact name.
    assert lookup.loaded == []


def test_mathematics_puts_its_library_first(lookup: Runner) -> None:
    answer = lookup.answer("Mechanics.inner", "--maths")
    assert answer["mathematics"]
    assert [group["library"] for group in answer["groups"]] == ["maths", "core", "extra", "far"]
    code, output = lookup.run("Hilbert space", "--math")
    assert code == 0, output
    first, _, library = output.splitlines()[:3]
    assert first == "Searched by words: up to 2 hit(s) per library; Maths first."
    assert library.startswith("Maths  maths@")


def test_words_are_shown_by_library_with_scores(lookup: Runner, world: World) -> None:
    code, output = lookup.run("Poisson bracket", "-k", "1")
    assert code == 0, output
    lines = output.splitlines()
    assert lines[0] == "Searched by words: up to 1 hit(s) per library."
    assert lines[2:4] == [
        f"Core  lib@{world.heads['lib'][:12]}",
        lines[3][:14] + "def Mechanics.poissonBracket  Core/Mechanics.lean:4",
    ]
    assert lines[3].startswith("   1  0.")
    assert lines[-1] == "Far Away  no declarations in this index"


def test_a_namespace_gains_from_the_hits_inside_it() -> None:
    names = {1: "Group.boost", 2: "Group.detRep", 3: "Other", 4: "Group.inv", 5: "Group", 6: ""}
    hits = [Hit(1, 0.80), Hit(2, 0.79), Hit(3, 0.785), Hit(4, 0.78), Hit(5, 0.775), Hit(6, 0.7)]
    found = namespace_first(hits, names.__getitem__, 4)
    # Group gains 0.01 * ln(1 + 3) = 0.0139, which puts it between Group.detRep and Other.
    assert [(hit.row, hit.score) for hit in found] == [(1, 0.80), (2, 0.79), (5, 0.775), (3, 0.785)]
    assert NAMESPACE_BOOST * math.log1p(3) == pytest.approx(0.0139, abs=1e-4)
    # Ties keep the row order, and asking for more than there are gives them all.
    tied = [Hit(9, 0.5), Hit(8, 0.5)]
    assert namespace_first(tied, {8: "A", 9: "B"}.__getitem__, 5) == [Found(8, 0.5), Found(9, 0.5)]
    # Namespaces deeper than NAMESPACE_PARTS gain nothing, and long names cost little.
    deep = {row: ".".join(["N"] * (row + 1)) for row in range(10)} | {10: "x." * 100_000 + "y"}
    deep_hits = [Hit(row, 0.5) for row in range(11)]
    started = time.perf_counter()
    ranked = namespace_first(deep_hits, deep.__getitem__, 11)
    assert time.perf_counter() - started < 5
    assert [hit.row for hit in ranked[:8]] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert {hit.row for hit in ranked[8:]} == {8, 9, 10}
    assert NAMESPACE_PARTS == 8


def test_hits_are_chosen_from_the_nearest_candidates(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Lookup(DenseIndex(world.index), order_of("Core", "Zeta"), world.sources)
    searched: list[int] = []
    search = engine.index.search_spans

    def spy(vector: Vectors, k: int, spans: Sequence[tuple[int, int]]) -> list[list[Hit]]:
        searched.append(k)
        return search(vector, k, spans)

    monkeypatch.setattr(engine.index, "search_spans", spy)
    embedder = tiny_embedder(world.model)
    answer = engine.find(
        "Poisson bracket",
        mathematics=False,
        embed=lambda text: embedder.embed([text], query=True),
        per_library=1,
    )
    assert searched == [CANDIDATES] * 3
    assert [len(group.hits) for group in answer.groups] == [1, 1, 1]


def never_embed(text: str) -> Vectors:
    raise AssertionError(f"embedded {text!r}")


def test_hits_per_library_are_bounded(
    lookup: Runner, world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert lookup.answer("Poisson bracket", "--per-library", "50")["per_library"] == 50
    for value in ("0", "51"):
        with pytest.raises(SystemExit) as exit_info:
            build_parser().parse_args(lookup.arguments("x", "-k", value))
        assert exit_info.value.code == 2
    error = capsys.readouterr().err
    assert "expected a positive whole number, not 0" in error
    assert "at most 50 hits per library" in error
    # The engine checks the bound itself, for callers other than the command line.
    engine = Lookup(DenseIndex(world.index), order_of("Core", "Zeta"), world.sources)
    for wanted in (0, 51):
        with pytest.raises(LookupFailed, match="hits per library must be between 1 and 50"):
            engine.find("x", mathematics=False, embed=never_embed, per_library=wanted)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "error: the query is empty"),
        (" \t ", "error: the query is empty"),
        ("x" * 1001, "error: the query is longer than 1000 characters"),
    ],
)
def test_bad_queries_are_refused(lookup: Runner, text: str, message: str) -> None:
    assert lookup.run(text) == (1, message + "\n")
    assert lookup.loaded == []


def test_names_and_paths_from_the_index_are_cleaned(
    lookup: Runner, world: World, tmp_path: Path
) -> None:
    tampered = tmp_path / "tampered"
    shutil.copytree(world.index, tampered)
    records = json.loads((tampered / "records.json").read_text(encoding="utf-8"))
    row = next(row for row in records["rows"] if row[4] == "Mechanics.boost")
    row[1] = "Core/Mech‮anics.lean"
    row[4] = "Mechanics.\x1b[2Jboost"
    (tampered / "records.json").write_text(json.dumps(records), encoding="utf-8")
    for query in ("Mechanics.\x1b[2Jboost", "Lorentz boost"):
        code, output = lookup.run(query, "-k", "3", index=tampered)
        assert code == 0, output
        assert "def Mechanics. [2Jboost  Core/Mech anics.lean:10" in output
        assert not any(char in output for char in "\x1b‮")


def test_a_sampled_index_says_so(lookup: Runner, world: World) -> None:
    sampled = world.build("sampled", sample=1)
    code, output = lookup.run("Poisson bracket", index=sampled)
    assert code == 0, output
    assert output.splitlines()[1] == (
        "This index holds only a sample of each source's declarations."
    )


def test_an_unreadable_index_or_unknown_model_is_an_error(
    lookup: Runner, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, output = lookup.run("x", index=world.root / "nowhere")
    assert code == 1
    assert output.startswith(f"error: {(world.root / 'nowhere').as_posix()} is not a readable")
    monkeypatch.delitem(MODELS, world.model.id)
    assert lookup.run("x") == (
        1,
        f"error: {world.index.as_posix()} was built with a model this version lacks\n",
    )


def test_a_store_is_read_through_its_live_index(
    lookup: Runner, world: World, tmp_path: Path
) -> None:
    store = IndexStore(tmp_path / "store")
    store.root.mkdir()
    name = "20261205T193000000000Z"
    shutil.copytree(world.index, store.root / name)
    store.publish(name)
    assert lookup.run("Mechanics.boost", index=store.root) == lookup.run("Mechanics.boost")
    (store.root / "current.json").write_text("{", encoding="utf-8")
    code, output = lookup.run("x", index=store.root)
    assert code == 1
    assert output.startswith(f"error: {(store.root / 'current.json').as_posix()} is not readable")


def order_of(*core_roots: str) -> LookupOrder:
    return LookupOrder(
        libraries=(
            Library("core", "Core", tuple(LibraryRoot("lib", root) for root in core_roots)),
            Library("extra", "Extra", (LibraryRoot("lib", "Extra"),)),
            Library("maths", "Maths", (LibraryRoot("maths", "Maths"),)),
        ),
        mathematics_first="maths",
        per_library=2,
    )


def test_the_index_must_agree_with_the_registry_and_the_order(world: World) -> None:
    index = DenseIndex(world.index)
    lib, maths, _ = world.sources
    with pytest.raises(LookupFailed, match="holds source maths, which the registry lacks"):
        Lookup(index, order_of("Core", "Zeta"), [lib])
    with pytest.raises(LookupFailed, match=r"Zeta/Energy\.lean in source lib is under no library"):
        Lookup(index, order_of("Core"), [lib, maths])


def test_rows_the_registry_now_excludes_are_not_served(world: World) -> None:
    lib, maths, far = world.sources
    narrowed = replace(lib, exclude=("Core.Mechanics",))
    engine = Lookup(DenseIndex(world.index), order_of("Core", "Zeta"), [narrowed, maths, far])
    exact = engine.find("Mechanics.inner", mathematics=False, embed=never_embed)
    assert [(group.library.id, len(group.hits)) for group in exact.groups] == [
        ("core", 0),
        ("extra", 0),
        ("maths", 1),
    ]
    embedder = tiny_embedder(world.model)
    words = engine.find(
        "Poisson bracket",
        mathematics=False,
        embed=lambda query: embedder.embed([query], query=True),
        per_library=50,
    )
    core = words.groups[0]
    assert {DenseIndex(world.index).rows[found.row][1] for found in core.hits} == {
        "Zeta/Energy.lean"
    }


def test_bad_settings_are_reported(lookup: Runner, tmp_path: Path) -> None:
    broken = tmp_path / "lookup.yaml"
    broken.write_text(yaml.safe_dump({**ORDER, "per_library": 0}), encoding="utf-8")
    code, output = lookup.run("x", "--order", str(broken))
    assert code == 1
    assert output.splitlines()[0] == f"{broken.as_posix()}: invalid"
    code, output = lookup.run("x", "--config", str(tmp_path / "missing.yaml"))
    assert code == 1
    assert output.splitlines()[0] == f"{(tmp_path / 'missing.yaml').as_posix()}: invalid"


def test_main_runs_a_lookup(lookup: Runner, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(lookup.arguments("Mechanics.boost")) == 0
    assert "def Mechanics.boost  Core/Mechanics.lean:10" in capsys.readouterr().out


@pytest.mark.parametrize("as_json", [True, False])
def test_the_answer_is_utf8_whatever_the_code_page(
    lookup: Runner,
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    as_json: bool,
) -> None:
    """Redirected to a file on Windows, standard output starts in the ANSI code page, often
    cp1252, which cannot encode names such as ``Mechanics.boost₁``."""
    renamed = tmp_path / "renamed"
    shutil.copytree(world.index, renamed)
    records = json.loads((renamed / "records.json").read_text(encoding="utf-8"))
    row = next(row for row in records["rows"] if row[4] == "Mechanics.boost")
    row[4] = "Mechanics.boost₁"
    (renamed / "records.json").write_text(json.dumps(records), encoding="utf-8")
    written = io.BytesIO()
    redirected = io.TextIOWrapper(written, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", redirected)
    extra = ("--json",) if as_json else ()
    assert main(lookup.arguments("Mechanics.boost₁", *extra, index=renamed)) == 0
    redirected.flush()
    output = written.getvalue().decode("utf-8")
    if as_json:
        answer = json.loads(output)
        assert answer["query"] == "Mechanics.boost₁"
        assert groups(answer)["core"] == [("Mechanics.boost₁", "Core/Mechanics.lean")]
    else:
        assert "def Mechanics.boost₁  Core/Mechanics.lean:10" in output


def test_lookup_needs_the_dense_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delattr(physrag.lookup, "commands", raising=False)
    monkeypatch.setitem(sys.modules, "physrag.lookup.commands", None)
    assert main(["lookup", "x", "--index", "y"]) == 2
    assert capsys.readouterr().out == (
        "physrag lookup needs the dense extra; physrag.lookup.commands is missing. "
        "Install it with: uv sync --extra dense\n"
    )
