"""The training pilots never train on an answer of the benchmark (threat model T24)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "experiments" / "leanexplore-bench"


def test_answers_of_the_benchmark_are_not_trained_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("training_pilot", SCRIPTS / "training.py")
    assert spec is not None
    assert spec.loader is not None
    training = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, training)
    spec.loader.exec_module(training)
    names = ["Dev.answer", "Test.answer", "Test.poor", "Free.one", "Free.two", "Not.indexed"]
    views = tmp_path / "views.jsonl"
    views.write_text(
        "".join(
            json.dumps({"concept_id": name, "views": {"nl_informal": "text"}}) + "\n"
            for name in names
        ),
        encoding="utf-8",
    )
    answers = {"development": {"Dev.answer": 3}, "test": {"Test.answer": 3, "Test.poor": 0}}
    benches = []
    for split, graded in answers.items():
        path = tmp_path / f"{split}.jsonl"
        found = [{"name": name, "grade": grade} for name, grade in graded.items()]
        path.write_text(json.dumps({"answers": found}) + "\n", encoding="utf-8")
        benches.append(str(path))
    usable, left_out, _ = training.usable_entries(set(names[:-1]), str(views), benches)
    assert sorted(entry["concept_id"] for entry in usable) == ["Free.one", "Free.two"]
    assert left_out == 3
