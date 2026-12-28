"""The training pilots never train on an answer of the benchmark (threat model T24)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from physrag.lookup.order import load_order
from physrag.lookup.sets import held_out
from physrag.registry.loader import load_registry

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "experiments" / "leanexplore-bench"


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


def test_the_ranker_trains_on_no_answer_of_the_benchmark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    ranker = importlib.import_module("ranker")
    order = load_order(ROOT / "config/lookup.yaml", load_registry(ROOT / "config/sources.yaml"))
    every = ranker.written_questions(ROOT, order, set())
    assert every
    assert not any(held_out(question["id"]) for question in every)
    # One of a question's answers, even a poor one, is enough to leave the question out.
    answer = next(q["right"][-1] for q in every if len(q["right"]) > 1)
    bench = tmp_path / "bench.jsonl"
    bench.write_text(json.dumps({"answers": [{"name": answer, "grade": 0}]}), encoding="utf-8")
    kept = ranker.written_questions(ROOT, order, ranker.barred_names([str(bench)]))
    assert kept == [question for question in every if answer not in question["right"]]
    assert len(kept) < len(every)


def test_repeated_questions_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    ranker = importlib.import_module("ranker")
    twice, once = {"source": "made", "id": "A"}, {"source": "bench", "id": "A"}
    assert ranker.without_repeats([twice, once, dict(twice)]) == [once]
    with pytest.raises(SystemExit):
        ranker.without_repeats([once, dict(once)])
