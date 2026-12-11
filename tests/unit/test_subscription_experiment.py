"""Regression tests for the experiment's isolation and expenditure boundaries."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest


@pytest.fixture
def experiment(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2] / "experiments/graph-retrieval"
    loaded = {}
    for name in ("agent_harness", "subscription_adapter", "subscription_benchmark"):
        spec = importlib.util.spec_from_file_location(name, root / (name + ".py"))
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        loaded[name] = module
    return loaded


def test_additive_tools(experiment: dict[str, Any]) -> None:
    harness = experiment["agent_harness"]
    backend = SimpleNamespace(
        grep=lambda *_: "grep",
        read=lambda *_: "read",
        lookup=lambda *_: "plain",
        graph_lookup=lambda *_: "graph",
    )
    tools = {arm: harness.arm_tools(arm, backend) for arm in "ABC"}
    assert [[s["name"] for s, _ in tools[a]] for a in "ABC"] == [
        ["grep", "read"],
        ["grep", "read", "lookup"],
        ["grep", "read", "lookup"],
    ]
    assert tools["B"][2][1]({"query": "x"}) == "plain"
    assert tools["C"][2][1]({"query": "x"}) == "graph"


@pytest.mark.parametrize(
    "path",
    [
        "../benchmarks/answers.yaml",
        "Mathlib/../answers.lean",
        "C:/secrets.lean",
        "Mathlib\\file.lean",
        "docs/results.md",
        "Mathlib//X.lean",
        "PhyslibAlpha/Mathematics/TauCeti/X.lean",
    ],
)
def test_read_boundary(experiment: dict[str, Any], path: str) -> None:
    backend = object.__new__(experiment["agent_harness"].Backend)
    assert backend.read(path, 1).startswith("error:")


def test_failed_discoveries_are_included(experiment: dict[str, Any]) -> None:
    records = [
        {
            "arm": "A",
            "success": success,
            "usage": {"totalTokens": tokens},
            "tool_calls": 1,
            "tool_response_bytes": 10,
            "source_files_inspected": ["Mathlib/X.lean"],
            "wall_seconds": 2,
            "turn_status": "completed",
        }
        for success, tokens in [(True, 100), (False, 200)]
    ]
    summary = experiment["subscription_benchmark"].aggregate(records)["A"]
    assert summary["usage"]["totalTokens"] == 300
    assert summary["tokens_per_success"]["totalTokens"] == 300
    assert summary["tool_calls"] == 2
    records[1]["usage"] = None
    assert (
        experiment["subscription_benchmark"].aggregate(records)["A"]["tokens_per_success"] is None
    )


@pytest.mark.parametrize(
    ("kind", "credits", "allowed"),
    [("apiKey", False, True), ("chatgpt", True, True), ("chatgpt", False, False)],
)
def test_no_paid_fallback(
    experiment: dict[str, Any], kind: str, credits: bool, allowed: bool
) -> None:
    adapter = object.__new__(experiment["subscription_adapter"].CodexSubscription)

    def call(method: str, _params: object) -> dict[str, Any]:
        if method == "account/read":
            return {"account": {"type": kind}}
        return {"ordinaryUsageAllowed": allowed, "rateLimits": {"credits": {"hasCredits": credits}}}

    adapter.call = call
    with pytest.raises(RuntimeError, match="STOP"):
        adapter.preflight()


def test_latest_cumulative_usage_not_summed(experiment: dict[str, Any], tmp_path: Path) -> None:
    adapter = object.__new__(experiment["subscription_adapter"].CodexSubscription)

    def call(method: str, _params: object) -> dict[str, Any]:
        if method == "thread/start":
            return {
                "model": "test",
                "reasoningEffort": "medium",
                "instructionSources": [],
                "thread": {"id": "fresh", "environments": []},
            }
        return {}

    adapter.call = call
    messages = iter(
        [
            {
                "method": "thread/tokenUsage/updated",
                "params": {"tokenUsage": {"total": {"totalTokens": 100}}},
            },
            {
                "method": "thread/tokenUsage/updated",
                "params": {"tokenUsage": {"total": {"totalTokens": 300}}},
            },
            {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
        ]
    )
    adapter.receive = lambda: next(messages)
    task = SimpleNamespace(id="x", prompt="find")
    result = adapter.run(
        task,
        "A",
        [],
        "instructions",
        {"model": "test", "effort": "medium", "max_seconds": 10, "empty_cwd": tmp_path},
    )
    assert result["usage"] == {"totalTokens": 300}
    assert result["error"] is None


def test_unexpected_tools_fail_closed(experiment: dict[str, Any], tmp_path: Path) -> None:
    adapter = object.__new__(experiment["subscription_adapter"].CodexSubscription)
    adapter.call = lambda method, _params: (
        {
            "model": "test",
            "reasoningEffort": "medium",
            "instructionSources": [],
            "thread": {"id": "fresh", "environments": []},
        }
        if method == "thread/start"
        else {}
    )
    adapter.receive = lambda: {
        "method": "item/tool/call",
        "id": 1,
        "params": {"tool": "web_search", "arguments": {}},
    }
    result = adapter.run(
        SimpleNamespace(id="x", prompt="find"),
        "A",
        [],
        "instructions",
        {"model": "test", "effort": "medium", "max_seconds": 10, "empty_cwd": tmp_path},
    )
    assert "Isolation violation" in result["error"]
    assert result["tool_calls"] == 0


def test_invalid_tool_arguments_return_error(experiment: dict[str, Any], tmp_path: Path) -> None:
    adapter = object.__new__(experiment["subscription_adapter"].CodexSubscription)
    adapter.call = lambda method, _params: (
        {
            "model": "test",
            "reasoningEffort": "medium",
            "instructionSources": [],
            "thread": {"id": "fresh", "environments": []},
        }
        if method == "thread/start"
        else {}
    )
    messages = iter(
        [
            {
                "method": "item/tool/call",
                "id": 1,
                "params": {"tool": "read", "arguments": {"count": 90}},
            },
            {
                "method": "thread/tokenUsage/updated",
                "params": {"tokenUsage": {"total": {"totalTokens": 100}}},
            },
            {"method": "turn/completed", "params": {"turn": {"status": "completed"}}},
        ]
    )
    adapter.receive = lambda: next(messages)
    replies: list[dict[str, Any]] = []
    adapter.send = replies.append
    tool = (
        {
            "name": "read",
            "description": "bounded read",
            "input_schema": {
                "type": "object",
                "properties": {"count": {"type": "integer", "maximum": 80}},
            },
        },
        lambda _args: pytest.fail("Invalid arguments must not execute"),
    )
    result = adapter.run(
        SimpleNamespace(id="x", prompt="find"),
        "A",
        [tool],
        "instructions",
        {
            "model": "test",
            "effort": "medium",
            "max_seconds": 10,
            "empty_cwd": tmp_path,
            "max_tool_calls": 20,
            "max_tool_bytes": 64000,
        },
    )
    assert replies[0]["result"]["contentItems"][0]["text"].startswith("error:")
    assert result["error"] is None
    assert result["tool_calls"] == 1
    assert result["telemetry_complete"]
