"""Evidence packets: a declaration's complete signature, module, import, docstring and
revision, with prerequisites from the graph, within a byte budget."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest

from physrag.api.cli import build_parser, context_command
from physrag.dense.index import DenseIndex
from physrag.graph.city import open_bundle
from physrag.graph.store import Graph, build_graph, load_graph
from physrag.lookup.context import (
    EVIDENCE,
    EVIDENCE_OFFSETS,
    ContextEngine,
    ContextError,
    assemble,
)
from support.city import Library, declaration, write_bundle
from support.evidence import LONG_DOC, with_evidence
from support.lookup import World, make_world


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("context"))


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
    out = root / f"graph-{len(edges)}"
    build_graph(
        open_bundle(write_bundle(out / "bundle", *libraries.values())),
        out / "g",
        roots={},
        excludes={},
    )
    return load_graph(out / "g")


def names(path: Path) -> list[str]:
    return [str(r[4]) for r in DenseIndex(path).rows]


def test_a_packet_holds_the_complete_statement_and_where_it_comes_from(
    world: World, tmp_path: Path
) -> None:
    path = with_evidence(world, tmp_path)
    engine = ContextEngine(DenseIndex(path))
    name = names(path)[1]
    (packet,) = engine.packets([name])
    assert packet["name"] == name
    assert packet["signature"].startswith(f"{name} {{A : Type}}")
    assert packet["signature"].endswith("True")
    assert packet["import"] == f"import {packet['module']}"
    assert packet["doc"] == f"About {name}."
    assert packet["source"]["commit"]
    assert packet["prerequisites"] == []
    assert packet["bytes"] <= 4000
    assert engine.packets(["No.Such.Declaration"]) == []
    assert engine.packets([name], library="elsewhere") == []


def test_prerequisites_are_what_the_statement_names_most_specific_first(
    world: World, tmp_path: Path
) -> None:
    path = with_evidence(world, tmp_path)
    all_names = names(path)
    first, common, rare = all_names[0], all_names[1], all_names[2]
    others = all_names[3:6]
    edges = [(first, common), (first, rare)] + [(other, common) for other in others]
    graph = world_graph(world, tmp_path, edges)
    engine = ContextEngine(DenseIndex(path), graph)
    row = engine.rows(first)[0]
    packet = engine.packet(row, budget=64_000)
    assert [p["name"] for p in packet["prerequisites"]] == [rare, common]
    assert packet["graph"] == graph.digest
    assert [p["name"] for p in engine.packet(row, prerequisites=1)["prerequisites"]] == [rare]
    assert engine.packet(engine.rows(rare)[0])["prerequisites"] == []


def test_a_small_budget_drops_prerequisites_then_doc_but_never_the_signature(
    world: World, tmp_path: Path
) -> None:
    path = with_evidence(world, tmp_path)
    all_names = names(path)
    graph = world_graph(world, tmp_path, [(all_names[0], all_names[1])])
    engine = ContextEngine(DenseIndex(path), graph)
    row = engine.rows(all_names[0])[0]
    whole = engine.packet(row, budget=64_000)
    assert whole["doc"] == LONG_DOC
    assert len(whole["prerequisites"]) == 1
    small = engine.packet(row, budget=whole["bytes"] - 1)
    assert small["prerequisites"] == []
    assert small["omitted"]["prerequisites"] == 1
    tiny = engine.packet(row, budget=900)
    assert tiny["omitted"]["doc"] is True
    assert tiny["doc"] == "First paragraph about the thing. …"
    assert tiny["signature"] == whole["signature"]
    assert tiny["bytes"] <= 900
    least = engine.packet(row, budget=1)
    assert least["doc"] == ""
    assert least["signature"] == whole["signature"]


def test_requests_out_of_range_and_damaged_evidence_are_refused(
    world: World, tmp_path: Path
) -> None:
    with pytest.raises(ContextError, match="holds no evidence"):
        ContextEngine(DenseIndex(world.index))
    path = with_evidence(world, tmp_path)
    engine = ContextEngine(DenseIndex(path))
    with pytest.raises(ContextError, match="budget"):
        engine.packet(0, budget=0)
    with pytest.raises(ContextError, match="prerequisites"):
        engine.packet(0, prerequisites=21)
    with pytest.raises(ContextError, match="not in the index"):
        engine.evidence(10_000)
    path = with_evidence(world, tmp_path / "damaged")
    (path / EVIDENCE).write_bytes(b"x" * (path / EVIDENCE).stat().st_size)
    with pytest.raises(ContextError, match=r"evidence\.bin does not match the manifest"):
        ContextEngine(DenseIndex(path))
    with pytest.raises(ContextError, match=r"row 0 is damaged"):
        ContextEngine(DenseIndex(path), verify=False).evidence(0)
    path = with_evidence(world, tmp_path / "short")
    np.save(path / EVIDENCE_OFFSETS, np.zeros(3, dtype=np.int64), allow_pickle=False)
    with pytest.raises(ContextError, match="offsets are"):
        ContextEngine(DenseIndex(path), verify=False)
    count = len(DenseIndex(path).rows)
    np.save(path / EVIDENCE_OFFSETS, np.zeros(count + 1, dtype=np.int64), allow_pickle=False)
    with pytest.raises(ContextError, match="cover"):
        ContextEngine(DenseIndex(path), verify=False)


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = context_command(build_parser().parse_args(["context", *argv]), out)
    return code, out.getvalue()


def test_physrag_context_prints_packets_and_names_it_cannot_find(
    world: World, tmp_path: Path
) -> None:
    path = with_evidence(world, tmp_path)
    name = names(path)[1]
    code, text = run(name, "No.Such", "--index", str(path), "--budget", "2000")
    assert code == 0
    document = json.loads(text)
    assert [p["name"] for p in document["packets"]] == [name]
    assert document["unknown"] == ["No.Such"]
    assert run("No.Such", "--index", str(path))[0] == 3
    code, text = run(name, "--index", str(world.index))
    assert code == 1
    assert "holds no evidence" in text
    code, text = run(*[name] * 21, "--index", str(path))
    assert code == 2


def test_assemble_shares_one_budget_and_never_cuts_a_signature(
    world: World, tmp_path: Path
) -> None:
    path = with_evidence(world, tmp_path)
    index = DenseIndex(path)
    all_names = names(path)
    edges = [(all_names[0], all_names[2]), (all_names[1], all_names[2])]
    engine = ContextEngine(index, world_graph(world, tmp_path, edges))
    rows = [0, 0, 1]
    whole = assemble(engine, rows, budget=64_000, prerequisites=5)
    assert [d["name"] for d in whole["declarations"]] == all_names[:2]
    assert whole["unfit"] == []
    assert whole["bytes"] <= 64_000
    assert all(d["import"] == f"import {d['module']}" for d in whole["declarations"])
    assert list(whole["prerequisites"]) == [all_names[2]]
    assert [d["prerequisites"] for d in whole["declarations"]] == [[all_names[2]]] * 2
    signature = whole["declarations"][0]["signature"]
    alone = assemble(engine, [0], budget=64_000, prerequisites=0)
    room = alone["bytes"] - len(json.dumps(alone["declarations"][0]["doc"]).encode()) + 2
    small = assemble(engine, rows, budget=room, prerequisites=5)
    assert [d["signature"] for d in small["declarations"]] == [signature]
    assert [u["name"] for u in small["unfit"]] == [all_names[1]]
    assert small["prerequisites"] == {}
    assert small["omitted"]["docs"] == 1
    with pytest.raises(ContextError, match="budget"):
        assemble(engine, rows, budget=0)
