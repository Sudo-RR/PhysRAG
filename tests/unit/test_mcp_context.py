from __future__ import annotations

import json
from pathlib import Path

import pytest

from physrag.dense.index import DenseIndex
from physrag.dense.store import IndexStore
from physrag.mcp.context import context_tools
from physrag.mcp.protocol import Tool, ToolFailed
from support.evidence import with_evidence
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
