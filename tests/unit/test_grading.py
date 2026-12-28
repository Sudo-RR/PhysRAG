"""The grader keeps to its cap and to the benchmark's rules (experiments/leanexplore-bench)."""

from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "experiments" / "leanexplore-bench"


@pytest.fixture
def grading(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return importlib.import_module("grading")


def reply(tokens: int) -> subprocess.CompletedProcess[str]:
    body = {
        "result": '{"1": 2}',
        "usage": {"input_tokens": tokens - 5, "output_tokens": 5},
        "modelUsage": {"claude-opus-5-5": {}},
    }
    return subprocess.CompletedProcess([], 0, json.dumps(body), "")


def test_grading_stops_at_the_cap_and_goes_on_from_there(
    grading: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows: list[dict[str, Any]] = [
        {"id": str(n), "query": "q", "answers": [], "candidates": [{"name": "a", "statement": ""}]}
        for n in range(50)
    ]
    source, out, ledger = (str(tmp_path / name) for name in ("tasks", "grades", "ledger"))
    grading.write(source, rows)
    monkeypatch.setattr(grading, "call", lambda _: reply(1000))
    monkeypatch.setattr(grading, "LARGEST", 1000)
    monkeypatch.setattr(grading, "CAP", 20_000)
    grading.grade(source, out, ledger)
    assert len(grading.read(out)) == 20
    grading.grade(source, out, ledger)  # the ledger is remembered
    assert len(grading.read(out)) == 20
    monkeypatch.setattr(grading, "CAP", 100_000)
    grading.grade(source, out, ledger)
    assert sorted(row["id"] for row in grading.read(out)) == sorted(row["id"] for row in rows)


def test_only_whole_grades_are_read(grading: Any) -> None:
    assert grading.parsed('Here: {"1": 0, "2": 3}', 2) == [0, 3]
    for bad in ("", "3", '{"1": 0}', '{"1": 0, "2": 4}', '{"1": 0, "2": true}', "{1: 2, 2: 2}"):
        assert grading.parsed(bad, 2) is None


def test_results_are_graded_only_as_far_as_the_first_known_answer(
    grading: Any, tmp_path: Path
) -> None:
    answers = [{"name": "Known", "grade": 2}, {"name": "Poor", "grade": 1}]
    paths = [str(tmp_path / name) for name in ("queries", "run", "eligible", "tasks", "grades")]
    queries, run, eligible, tasks, grades = paths
    grading.write(queries, [{"id": "q", "query": "x", "answers": answers}])
    found = ["Zeta", "Poor", "Renamed", "Alpha", "Known", "After"]
    grading.write(run, [{"id": "q", "mode": "words", "arms": {"shipped": found}}])
    texts = [{"name": n, "statement": n} for n in ("Zeta", "Poor", "Alpha", "Known", "After")]
    grading.write(eligible, texts)
    grading.tasks(queries, run, "shipped", eligible, tasks)
    (task,) = grading.read(tasks)
    assert [c["name"] for c in task["candidates"]] == ["Alpha", "Zeta"]
    assert [a["name"] for a in task["answers"]] == ["Known"]
    grading.write(grades, [{"id": "q", "grades": {"Alpha": 3, "Zeta": 1}}])
    grading.apply(queries, tasks, grades, str(tmp_path / "out"))
    (query,) = grading.read(str(tmp_path / "out"))
    assert query["answers"] == [*answers, {"name": "Alpha", "grade": 3}]
