"""physrag quality-oracle: each tuning query's answer ranked within the branches that hold
it, as a diagnostic of routing by hierarchy."""

from __future__ import annotations

import io
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
import yaml

from physrag.api.cli import build_parser, main, quality_oracle_command
from physrag.dense import commands as dense_commands
from physrag.dense.embed import Embedder, Vectors
from physrag.dense.index import DenseIndex, build
from physrag.dense.models import MODELS, EmbeddingModel
from physrag.lookup.engine import CANDIDATES, Lookup
from physrag.lookup.hierarchy import API_MAP, LEVELS, LIBRARY, NAMESPACE, label_rows
from physrag.lookup.oracle import (
    Branches,
    Measured,
    Routed,
    branch_rank,
    libraries_of_rows,
    measure,
    render,
    report_json,
    summary,
)
from physrag.lookup.order import load_order
from physrag.lookup.quality import KnownAnswer
from physrag.registry.loader import load_registry
from physrag.registry.urls import comparable_url
from physrag.resolve.git import CachedRepository, RemoteCache
from support.benchmark import registry_document, source_entry
from support.dense import tiny_embedder, write_model_files
from support.git_remote import LocalRemote

REPO_ROOT = Path(__file__).resolve().parents[2]
PHYSICS_URL = "https://github.com/example/physics.git"
MATHS_URL = "https://github.com/example/maths.git"
ORDER = {
    "schema_version": 1,
    "libraries": [
        {"id": "physics", "name": "Physics", "roots": [{"source": "physics", "module": "Physics"}]},
        {"id": "maths", "name": "Maths", "roots": [{"source": "maths", "module": "Maths"}]},
    ],
    "mathematics_first": "maths",
    "per_library": 2,
}
MECHANICS = """\
namespace Mechanics

/-- The Poisson bracket of two observables. -/
def poissonBracket (f g : Nat) : Nat := f + g

/-- The Poisson bracket is antisymmetric. -/
theorem bracket_comm : True := trivial

/-- A Lorentz boost. -/
def boost (v : Nat) : Nat := v

end Mechanics
"""
WAVES = """\
/-- The energy of a wave. -/
theorem Waves.energy : True := trivial

/-- A wave packet. -/
structure Packet where
  momentum : Nat
"""
INNER = """\
namespace Mechanics

/-- The inner product on a Hilbert space. -/
def inner (x y : Nat) : Nat := x * y

end Mechanics
"""
# The first byte of SHA-256 of an ID decides whether its query is held out.
TUNING = ("q0", "q2", "q3")
HELD_OUT = "q1"


@dataclass
class Oracle:
    root: Path
    url_map: dict[str, str]
    config: Path
    order: Path
    index: Path
    model: EmbeddingModel

    def lookup(self) -> Lookup:
        registry = load_registry(self.config)
        return Lookup(DenseIndex(self.index), load_order(self.order, registry), registry.sources)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Oracle:
    root = tmp_path_factory.mktemp("oracle")
    physics = LocalRemote(root / "physics")
    physics.commit(
        {
            "Physics/Mechanics/Basic.lean": MECHANICS,
            "Physics/Mechanics/API-map.md": "## Content\n\nRead by nobody here.\n",
            "Physics/Waves.lean": WAVES,
        }
    )
    maths = LocalRemote(root / "maths")
    maths.commit({"Maths/Algebra/Inner.lean": INNER})
    config = root / "sources.yaml"
    config.write_text(
        yaml.safe_dump(
            registry_document(
                source_entry("physics", PHYSICS_URL, "Physics"),
                source_entry("maths", MATHS_URL, "Maths"),
            )
        ),
        encoding="utf-8",
    )
    order = root / "lookup.yaml"
    order.write_text(yaml.safe_dump(ORDER), encoding="utf-8")
    url_map = {comparable_url(PHYSICS_URL): physics.url, comparable_url(MATHS_URL): maths.url}
    cache = RemoteCache(
        root / "cache" / "snapshots", protocols=("file",), url_map=url_map, partial=False
    )
    model = write_model_files(root / "pinned")
    build(tiny_embedder(model), load_registry(config).sources, cache, root / "index")
    return Oracle(root, url_map, config, order, root / "index", model)


def known(ident: str, library: str, *answers: str, query: str = "words") -> KnownAnswer:
    return KnownAnswer(id=ident, query=query, maths=False, library=library, answers=answers)


def test_the_ids_fall_in_the_splits_the_tests_expect() -> None:
    assert not any(known(ident, "physics").held_out for ident in TUNING)
    assert known(HELD_OUT, "physics").held_out


# Branches


def test_a_branch_is_every_row_that_shares_a_label() -> None:
    branches = Branches({"level": ["a", "b", None, "a"], "other": [None, None, None, None]})
    assert branches.tables["level"] == {"a": 0, "b": 1}
    first, second = branches.of("level", [0]), branches.of("level", [1, 2])
    assert first is not None
    assert second is not None
    assert first.tolist() == [True, False, False, True]
    assert second.tolist() == [False, True, False, False]
    assert branches.of("level", [2]) is None
    assert branches.of("other", [0, 1]) is None
    assert branches.labelled("level", "b").tolist() == [False, True, False, False]
    assert branches.labelled("level", "c").tolist() == [False] * 4


# Ranking within a branch


def nameless(_: int) -> str:
    return ""


def test_a_branch_ranks_only_its_rows() -> None:
    scores = np.array([0.9, 0.8, 0.95, 0.7, 0.85], dtype=np.float32)
    everything = np.ones(5, dtype=np.bool_)
    assert branch_rank(scores, everything, {1}, nameless) == 4
    assert branch_rank(scores, np.array([True, True, False, True, True]), {1}, nameless) == 3
    assert branch_rank(scores, everything, {3, 4}, nameless) == 3


def test_ties_are_broken_by_row() -> None:
    scores = np.full(3, 0.5, dtype=np.float32)
    assert branch_rank(scores, np.ones(3, dtype=np.bool_), {1}, nameless) == 2


def test_the_namespace_boost_reorders_the_candidates() -> None:
    names = ["Lorentz", "Lorentz.boost", "Lorentz.rotation"]
    scores = np.array([0.80, 0.805, 0.81], dtype=np.float32)
    assert branch_rank(scores, np.ones(3, dtype=np.bool_), {0}, names.__getitem__) == 1


def test_an_answer_below_the_candidates_has_no_rank() -> None:
    count = CANDIDATES + 1
    falling = np.linspace(1.0, 0.0, count, dtype=np.float32)
    everything = np.ones(count, dtype=np.bool_)
    assert branch_rank(falling, everything, {CANDIDATES - 1}, nameless) == CANDIDATES
    assert branch_rank(falling, everything, {CANDIDATES}, nameless) is None
    tied = np.full(count, 0.5, dtype=np.float32)
    assert branch_rank(tied, everything, {CANDIDATES - 1}, nameless) == CANDIDATES
    assert branch_rank(tied, everything, {CANDIDATES}, nameless) is None


# Measuring


def row_of(lookup: Lookup, name: str) -> int:
    return next(row for row, record in enumerate(lookup.index.rows) if record[4] == name)


def measured_world(world: Oracle) -> tuple[Lookup, list[Measured]]:
    lookup = world.lookup()
    labels = label_rows(
        lookup.index.rows,
        libraries_of_rows(lookup),
        {"physics": {"Physics/Mechanics"}},
    )
    queries = {
        "bracket": known(TUNING[0], "physics", "Mechanics.poissonBracket", query="bracket"),
        "energy": known(TUNING[1], "physics", "Waves.energy", query="energy"),
        "missing": known(TUNING[2], "maths", "Mechanics.boost", query="missing"),
        "held": known(HELD_OUT, "physics", "Mechanics.boost", query="held"),
    }
    targets = {"bracket": "Mechanics.poissonBracket", "energy": "Waves.energy"}

    def embed(text: str) -> Vectors:
        row = row_of(lookup, targets.get(text, "Mechanics.inner"))
        return np.asarray(lookup.index.vectors[row : row + 1])

    results = measure(
        [("set.yaml", query) for query in queries.values()],
        lookup=lookup,
        branches=Branches(labels),
        embed=embed,
    )
    return lookup, results


def test_every_level_ranks_the_answer_within_its_branch(world: Oracle) -> None:
    lookup, results = measured_world(world)
    assert [result.known.id for result in results] == list(TUNING)
    bracket, energy, missing = (result.levels for result in results)
    library_of = libraries_of_rows(lookup)
    served = sum(1 for library in library_of if library)
    physics = library_of.count("physics")
    assert {level: routed.rank for level, routed in bracket.items()} == dict.fromkeys(LEVELS, 1)
    assert bracket["global"].rows == served
    assert bracket[LIBRARY].rows == physics
    assert bracket["module"].rows == 3
    assert bracket[API_MAP] == Routed(1, 3, fallback=False)
    assert bracket[NAMESPACE].rows == 4
    assert energy[API_MAP] == Routed(1, physics, fallback=True)
    assert energy["role"].rows == 2
    assert energy["module"].rows == 2
    assert set(missing.values()) == {Routed(None, library_of.count("maths"), fallback=True)}


def test_the_totals_count_each_cutoff(world: Oracle) -> None:
    _, results = measured_world(world)
    totals = summary(results, API_MAP)
    assert totals["queries"] == 3
    assert (totals["found_in_1"], totals["found_in_200"]) == (2, 2)
    assert totals["mean_reciprocal_rank"] == round(2 / 3, 4)
    assert totals["fallbacks"] == 2
    assert summary([], API_MAP)["median_rows"] is None
    far = Measured("f", known("x", "physics"), {API_MAP: Routed(50, 9, fallback=False)})
    assert summary([far], API_MAP)["mean_reciprocal_rank"] == 0
    assert summary([far], API_MAP)["found_in_50"] == 1


def test_the_report_has_every_level_for_each_file(world: Oracle) -> None:
    lookup, results = measured_world(world)
    report = report_json(results, lookup.index)
    assert (report["kind"], report["split"], report["levels"]) == (
        "oracle-routing",
        "tuning",
        list(LEVELS),
    )
    assert list(report["files"]) == ["set.yaml"]
    assert report["files"]["set.yaml"] == report["all"]
    assert report["queries"][0]["levels"]["module"] == {"rank": 1, "rows": 3, "fallback": False}
    out = io.StringIO()
    render(report, out)
    text = out.getvalue()
    assert text.startswith(f"Index {lookup.index.manifest['digest']}, ")
    assert "\nAll files (3 tuning queries)\n" in text
    assert "\nset.yaml (3 tuning queries)\n" in text
    assert "  api-map           3        2" in text


# physrag quality-oracle


@pytest.fixture
def models(world: Oracle, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(MODELS, world.model.id, world.model)

    def load(
        model: EmbeddingModel, _: Path, max_tokens: int, batch: int, __: int | None
    ) -> Embedder:
        return tiny_embedder(model, max_tokens=max_tokens, batch_size=batch)

    monkeypatch.setattr(dense_commands, "load_embedder", load)


def queries_file(world: Oracle) -> Path:
    path = world.root / "known.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "queries": [
                    {
                        "id": TUNING[0],
                        "query": "Poisson bracket",
                        "maths": False,
                        "library": "physics",
                        "answers": ["Mechanics.poissonBracket"],
                    },
                    {
                        "id": HELD_OUT,
                        "query": "Lorentz boost",
                        "maths": False,
                        "library": "physics",
                        "answers": ["Mechanics.boost"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def run_oracle(world: Oracle, *extra: str, index: Path | None = None) -> tuple[int, str, str]:
    argv = ["quality-oracle", "--index", str(index or world.index), "--config", str(world.config)]
    args = build_parser().parse_args(
        [*argv, "--order", str(world.order), "--cache-dir", str(world.root / "cache"), *extra]
    )
    out, err = io.StringIO(), io.StringIO()
    code = quality_oracle_command(args, out, err, protocols=("file",), url_map=world.url_map)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.usefixtures("models")
def test_physrag_quality_oracle_measures_the_tuning_queries(world: Oracle) -> None:
    path = queries_file(world)
    code, out, err = run_oracle(world, "--queries", str(path), "--queries", str(path), "--json")
    assert (code, err) == (0, "")
    report = json.loads(out)
    assert [query["id"] for query in report["queries"]] == [TUNING[0], TUNING[0]]
    assert report["all"][API_MAP]["fallbacks"] == 0
    assert report["all"][API_MAP]["median_rows"] == 3
    code, text, _ = run_oracle(world, "--queries", str(path))
    assert code == 0
    assert f"\n{path.as_posix()} (1 tuning queries)\n" in text


@pytest.mark.usefixtures("models")
def test_physrag_quality_oracle_reads_no_upstream_file(
    world: Oracle, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: object, **__: object) -> bytes:
        raise AssertionError("an upstream file was read")

    monkeypatch.setattr(CachedRepository, "read_file", refuse)
    code, out, err = run_oracle(world, "--queries", str(queries_file(world)), "--json")
    assert (code, err) == (0, "")
    assert json.loads(out)["all"][API_MAP]["fallbacks"] == 0


def test_physrag_quality_oracle_reads_the_known_answers_by_default(
    world: Oracle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(REPO_ROOT)
    code, _, err = run_oracle(world)
    assert code == 1
    assert err.startswith("benchmarks/known-answers.yaml")


def test_physrag_quality_oracle_reports_bad_files(world: Oracle) -> None:
    broken = world.root / "broken.yaml"
    broken.write_text("schema_version: 2\n", encoding="utf-8")
    for option in ("--config", "--order"):
        code, _, err = run_oracle(world, option, str(broken))
        assert code == 1
        assert err.startswith(broken.as_posix())


def test_physrag_quality_oracle_reports_a_missing_index(world: Oracle) -> None:
    path = queries_file(world)
    code, out, err = run_oracle(world, "--queries", str(path), index=world.root / "nothing")
    assert (code, out) == (1, "")
    assert err.startswith("error: ")


def test_main_runs_physrag_quality_oracle(
    world: Oracle, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["quality-oracle", "--index", str(world.root / "nothing"), "--config", str(world.config)]
    assert main([*argv, "--order", str(world.order), "--queries", str(queries_file(world))]) == 1
    assert capsys.readouterr().err.startswith("error: ")


def test_physrag_quality_oracle_needs_the_dense_extra(
    world: Oracle, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "physrag.lookup.oracle", None)
    code, _, err = run_oracle(world)
    assert code == 2
    assert "needs the dense extra" in err
