"""Graph-assisted ranking: what a query's best hits name in their statements is lifted, within
a bound, and may join the candidates; opt-in through physrag quality --graph."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from physrag.api.cli import build_parser, quality_command
from physrag.dense.index import DenseIndex, Hit
from physrag.graph.city import open_bundle
from physrag.graph.rank import WEIGHT, GraphRanking
from physrag.graph.store import Graph, GraphError, build_graph, load_graph
from physrag.lookup.engine import Lookup
from physrag.lookup.order import load_order
from physrag.lookup.service import LookupService
from physrag.registry.loader import load_registry
from support.city import Library, declaration, write_bundle
from support.dense import tiny_embedder
from support.lookup import Models, World, make_world


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("rank"))


def lookup_of(world: World) -> Lookup:
    registry = load_registry(world.config)
    return Lookup(DenseIndex(world.index), load_order(world.order, registry), registry.sources)


def plain_names(world: World, text: str) -> list[str]:
    lookup = lookup_of(world)
    embedder = tiny_embedder(world.model)
    answer = lookup.find(
        text, mathematics=False, embed=lambda q: embedder.embed([q], query=True), per_library=5
    )
    return [str(lookup.index.rows[f.row][4]) for f in answer.groups[0].hits]


def world_graph(world: World, root: Path, edges: list[tuple[str, str]]) -> Graph:
    """A graph of the world's index rows at the index's revisions, with TYPE edges."""
    index = DenseIndex(world.index)
    commits = {str(c["source"]): str(c["commit"]) for c in index.manifest["corpus"]}
    libraries = {
        source: Library(source, commit, f"https://example.invalid/{source}")
        for source, commit in commits.items()
    }
    source_of: dict[str, str] = {}
    for source, path, _line, _kind, name in index.rows:
        module = str(path).removesuffix(".lean").replace("/", ".")
        libraries[str(source)].add(module, declaration(str(name), module))
        source_of[str(name)] = str(source)
    for start, end in edges:
        libraries[source_of[start]].edge(start, end, "type")
    path = write_bundle(root / "bundle", *libraries.values())
    build_graph(open_bundle(path), root / "graph", roots={}, excludes={})
    return load_graph(root / "graph")


def spans_of(lookup: Lookup) -> dict[str, tuple[tuple[int, int], ...]]:
    return {library.id: lookup.spans(library.id) for library in lookup.order.libraries}


def test_what_the_best_hits_name_is_lifted(world: World, tmp_path: Path) -> None:
    before = plain_names(world, "Lorentz boost")
    assert len(before) >= 2
    graph = world_graph(world, tmp_path, [(before[0], before[-1])])
    lookup = lookup_of(world)
    ranking = GraphRanking(
        graph, lookup.index, spans_of(lookup), libraries=frozenset({"example"}), weight=1.0
    )
    embedder = tiny_embedder(world.model)
    answer = lookup.find(
        "Lorentz boost",
        mathematics=False,
        embed=lambda q: embedder.embed([q], query=True),
        per_library=5,
        expand=ranking,
    )
    after = [str(lookup.index.rows[f.row][4]) for f in answer.groups[0].hits]
    assert after[0] == before[-1]
    # Each hit keeps its similarity as its score, and an exact name is answered as before.
    exact = lookup.find(
        before[0],
        mathematics=False,
        embed=lambda q: embedder.embed([q], query=True),
        expand=ranking,
    )
    assert exact.mode == "exact"
    status = ranking.status()
    assert status["libraries"] == ["example"]
    assert status["weight"] == 1.0
    assert status["joinedRows"] == len(lookup.index.rows)


def test_reached_rows_outside_the_candidates_join_them(world: World, tmp_path: Path) -> None:
    before = plain_names(world, "Lorentz boost")
    graph = world_graph(world, tmp_path, [(before[0], before[1]), (before[0], before[2])])
    lookup = lookup_of(world)
    ranking = GraphRanking(
        graph, lookup.index, spans_of(lookup), libraries=frozenset({"example"}), weight=0.5, extra=1
    )
    rows = {str(r[4]): i for i, r in enumerate(lookup.index.rows)}
    vector = tiny_embedder(world.model).embed(["Lorentz boost"], query=True)
    lift = ranking.lift("example", [rows[before[0]]], [Hit(rows[before[0]], 0.9)], vector)
    assert lift.lifts == {rows[before[1]]: 0.5, rows[before[2]]: 0.5}
    # At most `extra` new candidates, best score then row first, with their own cosine.
    (hit,) = lift.extra
    assert hit.row == min(rows[before[1]], rows[before[2]])
    expected = float(np.asarray(lookup.index.vectors[hit.row]) @ vector[0])
    assert hit.score == pytest.approx(expected)
    # Libraries it does not apply to, and seeds that name nothing, are left alone.
    assert ranking.lift("second", [rows[before[0]]], [], vector).lifts == {}
    assert ranking.lift("example", [rows[before[-1]]], [], vector).lifts == {}
    assert (
        ranking.lift(
            "example", [rows[before[0]]], [Hit(r, 0.1) for r in rows.values()], vector
        ).extra
        == ()
    )


def test_a_graph_of_other_revisions_is_refused(world: World, tmp_path: Path) -> None:
    lone = Library("example", "e" * 40, "https://example.invalid/example")
    lone.add("Example.Basic", declaration("Example.one", "Example.Basic"))
    build_graph(
        open_bundle(write_bundle(tmp_path / "b", lone)), tmp_path / "g", roots={}, excludes={}
    )
    lookup = lookup_of(world)
    with pytest.raises(GraphError, match="cannot be joined"):
        GraphRanking(load_graph(tmp_path / "g"), lookup.index, spans_of(lookup))


@pytest.fixture
def models(world: World, monkeypatch: pytest.MonkeyPatch) -> Models:
    return Models(world, monkeypatch)


def write_queries(world: World) -> Path:
    path = world.root / "graph-known.yaml"
    query = {
        "id": "boost",
        "query": "Lorentz boost",
        "maths": False,
        "library": "example",
        "answers": ["Mechanics.boost"],
    }
    path.write_text(yaml.safe_dump({"schema_version": 1, "queries": [query]}), encoding="utf-8")
    return path


def run_quality(world: World, graph: Path, *extra: str) -> tuple[int, str, str]:
    argv = ["quality", "--index", str(world.index), "--config", str(world.config)]
    argv += ["--order", str(world.order), "--queries", str(write_queries(world))]
    args = build_parser().parse_args([*argv, "--graph", str(graph), *extra])
    out, err = io.StringIO(), io.StringIO()
    code = quality_command(args, out, err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.usefixtures("models")
def test_physrag_quality_records_the_graph_it_ranked_with(world: World, tmp_path: Path) -> None:
    graph = world_graph(world, tmp_path, [])
    code, out, err = run_quality(world, graph.path, "--json")
    assert (code, err) == (0, "")
    report = json.loads(out)
    assert report["graph"]["graph"] == graph.digest
    assert report["graph"]["weight"] == WEIGHT
    assert report["graph"]["libraries"] == ["mathlib"]
    code, text, _ = run_quality(world, graph.path)
    assert code == 0
    assert f"Ranked with graph {graph.digest[:19]}" in text


@pytest.mark.usefixtures("models")
def test_physrag_quality_refuses_a_graph_that_does_not_fit(world: World, tmp_path: Path) -> None:
    code, out, err = run_quality(world, tmp_path / "absent")
    assert (code, out) == (1, "")
    assert err.startswith("error: no graph")
    lone = Library("example", "e" * 40, "https://example.invalid/example")
    lone.add("Example.Basic", declaration("Example.one", "Example.Basic"))
    build_graph(
        open_bundle(write_bundle(tmp_path / "b", lone)), tmp_path / "g", roots={}, excludes={}
    )
    code, out, err = run_quality(world, tmp_path / "g")
    assert (code, out) == (1, "")
    assert "cannot be joined" in err


@pytest.mark.usefixtures("models")
def test_a_service_without_a_graph_reports_none(world: World) -> None:
    registry = load_registry(world.config)
    service = LookupService(
        world.index,
        load_order(world.order, registry),
        registry.sources,
        verify=False,
        threads=None,
        cache_dir=world.root / "cache",
    )
    assert service.graph_status() is None
