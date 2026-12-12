"""Experimental metric boundaries: fixed budgets, target clusters and missing usage."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest


def load(name: str) -> Any:
    path = Path(__file__).resolve().parents[2] / "experiments/final-retrieval" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_union_uses_one_shared_budget() -> None:
    common = load("evaluation_common")
    left, right = [1, 2, 3, 4], [1, 5, 6, 7]
    assert common.balanced_union(left, right, 4) == [1, 2, 5, 3]
    assert len(common.balanced_union(left, right, 6)) == 6


def test_external_styles_are_clustered_by_target() -> None:
    common = load("evaluation_common")
    records = [
        {"unit": unit, "split": "external", "methods": {"A": {"rr10": 0}, "B": {"rr10": gain}}}
        for unit, gain in [("target1", 1), ("target1", 1), ("target2", -1)]
    ]
    result = common.interval(records, "B")
    assert result["units"] == 2
    assert result["queries"] == 3
    assert result["cluster"] == "target"
    assert result["change"] == pytest.approx(1 / 3)
    assert result["ci95"] == [-1, 1]


def test_missing_telemetry_forbids_tokens_per_success() -> None:
    analysis = load("agent_analysis")
    records = [
        {
            "success": success,
            "usage": usage,
            "telemetry_complete": usage is not None,
            "tool_calls": 1,
            "tool_response_bytes": 10,
            "wall_seconds": 1,
        }
        for success, usage in [(True, {"totalTokens": 100}), (False, None)]
    ]
    result = analysis.aggregate(records)
    assert result["reported_tokens_sum"]["totalTokens"] == 100
    assert result["sum_is_lower_bound"]
    assert result["tokens_per_accepted"] is None
    assert result["tool_calls"] == 2


def test_failed_attempts_increase_cost_per_success() -> None:
    analysis = load("agent_analysis")
    rows = [
        {
            "success": success,
            "usage": {
                "totalTokens": tokens,
                "inputTokens": tokens,
                "cachedInputTokens": 0,
                "outputTokens": 0,
            },
            "telemetry_complete": True,
            "tool_calls": 1,
            "tool_response_bytes": 10,
            "wall_seconds": 1,
        }
        for success, tokens in [(True, 100), (False, 200)]
    ]
    result = analysis.aggregate(rows)
    assert result["tokens_per_accepted"] == 300
    assert result["uncached_input_plus_output_per_accepted"] == 300
