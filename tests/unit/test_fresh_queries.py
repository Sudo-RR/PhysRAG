"""The new queries hide the answer, and only public text leaves (experiments/fresh-queries)."""

from __future__ import annotations

import importlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "experiments" / "fresh-queries"


@pytest.fixture
def queries(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.syspath_prepend(str(SCRIPTS.parent / "leanexplore-bench"))
    return importlib.import_module("queries")


def test_a_statement_loses_its_name(queries: Any) -> None:
    assert queries.nameless("lemma add_zero (a : M) : a + 0 = a", "Foo.add_zero") == (
        "lemma _____ (a : M) : a + 0 = a"
    )
    assert queries.nameless("Foo.add_zero.{u} (a : M) : a + 0 = a", "Foo.add_zero") is None
    assert queries.nameless("lemma other (a : M) : a = a", "Foo.add_zero") is None


def test_a_query_that_gives_the_name_away_is_refused(queries: Any) -> None:
    target = {"kind": "words", "name": "Real.exp_add"}
    assert queries.fault("uses Real.exp_add", target) == "gives the name away"
    assert queries.fault("the exponential of a sum", target) is None
    assert queries.fault("Real.exp_add", {**target, "kind": "name"}) is None
    assert queries.fault("exp of a sum", {**target, "name": "Real.exp"}) is None
    assert queries.fault("", target) is not None
    assert queries.fault("exponential of a sum lean4", target) is not None
    assert queries.fault("exp_sum", {**target, "kind": "need"}) == "guesses a name"
    assert queries.fault("theorem e (a : Nat) : a = a", {**target, "kind": "statement"}) is not None


def test_a_use_is_shown_without_the_name(queries: Any, tmp_path: Path) -> None:
    (tmp_path / "Mathlib").mkdir()
    (tmp_path / "Mathlib/B.lean").write_text(
        "theorem b : 1 = 1 := by\n  rw [A.a_b, A.a_b']\n\n-- A.a_b\ntheorem c : 1 = 1 := A.a_b\n",
        encoding="utf-8",
    )
    found = queries.uses(tmp_path, {"A.a_b": "Mathlib/A.lean"})
    assert found == {"A.a_b": ["theorem b : 1 = 1 := by\n  rw [_____, A.a_b']"]}
    assert queries.uses(tmp_path, {"A.a_b": "Mathlib/B.lean"}) == {}


def test_only_the_public_query_is_sent(
    queries: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[str, dict[str, Any]]] = []

    def get(_: Any, path: str, /, **given: Any) -> dict[str, Any] | None:
        sent.append((path, given))
        return None if given["q"] == "b" else {"results": [{"name": "X", "source_text": "t"}]}

    monkeypatch.setattr(queries.Service, "get", get)
    rows = [{"id": q, "query": q, "answers": [{"name": "secret", "grade": 3}]} for q in "ab"]
    source, out = tmp_path / "queries.jsonl", tmp_path / "out.jsonl"
    queries.write(str(source), rows)
    queries.ask(str(source), str(out))
    assert sent == [("search", {"q": q, "limit": 10, "packages": "Mathlib"}) for q in "ab"]
    assert [row["documents"] for row in queries.read(str(out))] == [["X"], []]
    assert [row["failed"] for row in queries.read(str(out))] == [False, True]


def test_the_models_must_run_on_this_machine(queries: Any) -> None:
    with pytest.raises(ValueError, match="this machine"):
        queries.reply("https://example.org", "", "", 1, 1, 0.0)


def test_every_kind_has_a_question(queries: Any) -> None:
    for kind in queries.KINDS:
        for number in ("000", "001"):
            target = {"id": f"{kind}-{number}", "kind": kind, "statement": "lemma _____ : 1 = 1"}
            assert queries.asked(target).endswith("lemma _____ : 1 = 1")


def test_the_judge_sees_both_tools_results_mixed(
    queries: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [("a", "about a"), ("right", ""), ("z", "")]
    texts = [f"lemma {n}\nw\nM\n" + (f"{d}\n" if d else "") + f"lemma {n} : P" for n, d in rows]
    index = SimpleNamespace(
        rows=[["mathlib", "M.lean", 1, "theorem", name] for name, _ in rows],
        text=texts.__getitem__,
        has_texts=True,
        manifest={"extraction": {"version": 3}},
    )
    lookup = SimpleNamespace(index=index, spans=lambda _: [(0, 3)])
    fake = SimpleNamespace(open_lookup=lambda *_: lookup)
    monkeypatch.setitem(sys.modules, "descriptions", fake)
    paths = [str(tmp_path / name) for name in ("queries", "ours", "theirs", "out")]
    queries.write(paths[0], [{"id": "1", "query": "q", "answers": [{"name": "right", "grade": 3}]}])
    queries.write(paths[1], [{"id": "1", "arms": {"shipped": ["z", "right", "after"]}}])
    queries.write(paths[2], [{"id": "1", "documents": ["new", "a"], "texts": ["lemma new", "no"]}])
    queries.pool("", "", *paths)
    (made,) = queries.read(paths[3])
    assert made["candidates"] == [
        {"name": "a", "statement": "/-- about a -/\nlemma a : P"},
        {"name": "new", "statement": "lemma new"},
        {"name": "z", "statement": "lemma z : P"},
    ]


def test_the_set_holds_only_accepted_queries_that_leanexplore_can_answer(
    queries: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def urlopen(request: Any, **_: Any) -> io.BytesIO:
        asked.append(request.full_url)
        first = "offset=0" in request.full_url
        names = ["A.a", "A.b"] if first else ["A.d"]
        body = {"results": [{"name": n} for n in names], "next_offset": 2 if first else None}
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(queries.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(queries, "EVERY", 0.0)
    monkeypatch.setattr(queries.Service.__init__, "__defaults__", (0.0,))
    monkeypatch.setattr(queries, "KINDS", ("words",))
    monkeypatch.setattr(queries, "FEWEST", 1)
    paths = [str(tmp_path / name) for name in ("targets", "written", "graded", "out")]
    base = {"kind": "words", "path": "Mathlib/A.lean", "pilot": False}
    rows: list[tuple[str, str, str | None, int]] = [
        ("1", "A.a", "one", 3),
        ("2", "A.b", "two", 1),
        ("3", "A.c", "three", 3),
    ]
    rows += [("4", "A.d", "four", 2), ("5", "A.a", "One", 3), ("6", "A.a", None, 0)]
    queries.write(paths[0], [{**base, "id": i, "name": n} for i, n, _, _ in rows])
    queries.write(paths[1], [{"id": i, "query": q} for i, _, q, _ in rows])
    queries.write(paths[2], [{"id": i, "grades": {n: g}} for i, n, _, g in rows])
    queries.freeze(*paths)
    assert [row["query"] for row in queries.read(paths[3])] == ["one", "four"]
    assert len(asked) == 2  # one file, two pages
    assert asked[0].startswith("https://www.leanexplore.com/api/v2/files/contents?path=Mathlib.A&")


def test_an_earlier_sets_declarations_are_left_out(queries: Any, tmp_path: Path) -> None:
    earlier = tmp_path / "targets.jsonl"
    queries.write(
        str(earlier), [{"name": "A.drawn", "kind": "words"}, {"answers": [{"name": "B.b"}]}]
    )
    assert queries.used_names((str(earlier),)) == {"A.drawn", "B.b"}
