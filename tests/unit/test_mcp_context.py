from __future__ import annotations

import json
from pathlib import Path

import pytest

from physrag.dense.index import DenseIndex
from physrag.dense.store import IndexStore
from physrag.mcp.context import context_tools
from physrag.mcp.protocol import Tool, ToolFailed
from support.evidence import with_evidence, world_graph
from support.lookup import FIRST, Models, World, make_world, service_for


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("mcp-context"))


@pytest.fixture
def tools(world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Tool]:
    Models(world, monkeypatch)
    evidence = with_evidence(world, tmp_path / "evidence")
    store = IndexStore(tmp_path / "store")
    store.root.mkdir()
    evidence.rename(store.root / FIRST)
    store.publish(FIRST)
    return {tool.name: tool for tool in context_tools(service_for(world, store.root))}


def test_context_answers_names_with_complete_signatures_and_names_unknown_ones(
    tools: dict[str, Tool], world: World
) -> None:
    name = str(DenseIndex(world.index).rows[0][4])
    answer = json.loads(tools["context"].call({"names": [name, "No.such"], "budget": 64_000}))
    assert [d["name"] for d in answer["declarations"]] == [name]
    assert answer["declarations"][0]["signature"].startswith(name)
    assert answer["declarations"][0]["import"].startswith("import ")
    assert answer["unknown"] == ["No.such"]
    with pytest.raises(ToolFailed):
        tools["context"].call({"names": []})
    with pytest.raises(ToolFailed):
        tools["context"].call({"names": [name], "budget": 0})


def test_lookup_context_returns_hits_with_their_evidence_under_one_budget(
    tools: dict[str, Tool], world: World
) -> None:
    name = str(DenseIndex(world.index).rows[0][4])
    answer = json.loads(tools["lookup_context"].call({"query": name, "budget": 64_000}))
    assert answer["hits"][0]["name"] == name
    assert [d["name"] for d in answer["context"]["declarations"]][:1] == [name]
    assert answer["context"]["bytes"] <= 64_000
    with pytest.raises(ToolFailed):
        tools["lookup_context"].call({"query": name, "unknown": 1})


def test_a_changed_evidence_file_is_a_tool_error(tools: dict[str, Tool], tmp_path: Path) -> None:
    live = next((tmp_path / "store").glob(f"{FIRST}*"))
    evidence = live / "evidence.bin"
    evidence.write_bytes(b"x" * evidence.stat().st_size)
    with pytest.raises(ToolFailed, match="does not match the manifest"):
        tools["context"].call({"names": ["Anything"]})


def test_whole_response_including_unknown_names_and_hits_obeys_budget(
    tools: dict[str, Tool], world: World
) -> None:
    name = str(DenseIndex(world.index).rows[0][4])
    for tool, given in (
        ("context", {"names": [name, "missing" + "語" * 90]}),
        ("lookup_context", {"query": name}),
    ):
        for budget in (1500, 2200, 4000, 64000):
            text = tools[tool].call({**given, "budget": budget})
            answer = json.loads(text)
            document = answer["context"] if tool == "lookup_context" else answer
            assert len(text.encode("utf-8")) <= budget
            assert document["bytes"] == len(text.encode("utf-8"))
        with pytest.raises(ToolFailed, match="required response metadata"):
            tools[tool].call({**given, "budget": 1})


def test_mcp_evidence_checksums_are_mandatory_even_without_lookup_verify(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    Models(world, monkeypatch)
    path = with_evidence(world, tmp_path)
    service = service_for(world, path)
    service.verify = False
    engine_tools = {t.name: t for t in context_tools(service)}
    evidence = path / "evidence.bin"
    evidence.write_bytes(b"x" * evidence.stat().st_size)
    with pytest.raises(ToolFailed, match="does not match the manifest"):
        engine_tools["context"].call({"names": [str(DenseIndex(world.index).rows[0][4])]})


def test_mcp_graph_supplies_prerequisites_and_rejects_incompatible_revisions(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:

    Models(world, monkeypatch)
    path = with_evidence(world, tmp_path)
    index = DenseIndex(path)
    first, second = (str(r[4]) for r in index.rows[:2])
    graph = world_graph(world, tmp_path, [(first, second)])
    service = service_for(world, path)
    tool = context_tools(service, graph)[0]
    answer = json.loads(tool.call({"names": [first], "budget": 64000}))
    assert second in answer["prerequisites"]
    assert answer["graph"] == graph.digest
    index.manifest["corpus"][0]["commit"] = "f" * 40
    monkeypatch.setattr(service, "live_index", lambda: index)
    with pytest.raises(ToolFailed, match="incompatible context graph"):
        context_tools(service, graph)[0].call({"names": [first]})


def test_missing_evidence_is_an_explicit_tool_error(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    Models(world, monkeypatch)
    service = service_for(world, world.index)
    with pytest.raises(ToolFailed, match="holds no evidence"):
        context_tools(service)[0].call({"names": ["Anything"]})
