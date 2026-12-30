"""physrag quality: the lookup measured against queries with known answers."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.api.cli import build_parser, main, quality_command
from physrag.dense.index import DenseIndexError
from physrag.dense.models import RERANK_MODEL
from physrag.lookup.order import LookupOrder, load_order
from physrag.lookup.quality import (
    DEPTH,
    MAX_FILE_BYTES,
    KnownAnswer,
    KnownAnswersInvalid,
    Result,
    load_known_answers,
    load_schema,
    measure,
    parse_known_answers,
    render,
    report_json,
    summary,
)
from physrag.lookup.service import LookupService
from physrag.registry.loader import load_registry
from support.lookup import ORDER, Models, World, make_world

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMITTED = REPO_ROOT / "benchmarks" / "known-answers.yaml"
INDEX = {"digest": "sha256:abc", "model": "tiny-test", "count": 1234, "sample": None}


@pytest.fixture(scope="module")
def order() -> LookupOrder:
    return load_order(
        REPO_ROOT / "config" / "lookup.yaml", load_registry(REPO_ROOT / "config" / "sources.yaml")
    )


def query(**fields: Any) -> dict[str, Any]:
    return {
        "id": "inner-product",
        "query": "inner product",
        "maths": True,
        "library": "mathlib",
        "answers": ["inner"],
    } | fields


def document(*queries: dict[str, Any]) -> str:
    return yaml.safe_dump({"schema_version": 1, "queries": list(queries) or [query()]})


def problems(text: str, order: LookupOrder) -> list[tuple[str, str]]:
    with pytest.raises(KnownAnswersInvalid) as raised:
        parse_known_answers(text, order)
    return [(problem.location, problem.message) for problem in raised.value.problems]


def known(
    id: str = "q", library: str = "physlib", answers: tuple[str, ...] = ("A",)
) -> KnownAnswer:
    return KnownAnswer(
        id=id, query=f"words for {id}", maths=False, library=library, answers=answers
    )


def reply(groups: Mapping[str, list[str]]) -> dict[str, Any]:
    """A lookup's JSON with these hit names in these libraries' groups."""
    return {
        "groups": [
            {
                "library": library,
                "hits": [{"rank": rank, "name": name} for rank, name in enumerate(names, 1)],
            }
            for library, names in groups.items()
        ]
    }


# The committed file and schema


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema())


def test_committed_file_is_valid_and_about_half_held_out(order: LookupOrder) -> None:
    queries = load_known_answers(COMMITTED, order)
    assert len(queries) >= 60
    held_out = sum(1 for q in queries if q.held_out)
    assert 0.3 < held_out / len(queries) < 0.7
    assert {q.library for q in queries} == {"physlib", "physlib-alpha", "mathlib"}
    assert all(q.maths for q in queries if q.library == "mathlib")
    assert not any(q.maths for q in queries if q.library != "mathlib")


def test_a_query_is_held_out_when_the_first_byte_of_its_ids_hash_is_odd() -> None:
    for id in ("cauchy-schwarz-real", "gauss-law", "a", "b", "c"):
        odd = hashlib.sha256(id.encode()).digest()[0] % 2 == 1
        assert known(id).held_out is odd


# Parsing and checks


def test_a_file_is_parsed(order: LookupOrder) -> None:
    parsed = parse_known_answers(document(query(answers=["inner", "dot"])), order)
    assert parsed == (
        KnownAnswer("inner-product", "inner product", True, "mathlib", ("inner", "dot")),
    )


def test_every_problem_is_listed(order: LookupOrder) -> None:
    text = document(
        query(),
        query(library="nowhere"),
        query(id="twice", answers=["a", "a"]),
    )
    assert problems(text, order) == [
        ("queries[1].id", "query inner-product again"),
        ("queries[1].library", "the lookup order has no library nowhere"),
        ("queries[2].answers", "an answer appears twice"),
    ]


def test_schema_and_yaml_problems_are_reported(order: LookupOrder) -> None:
    assert problems(document(query(answers=[])), order)[0][0] == "queries[0].answers"
    assert problems("queries: [", order)[0][1].startswith("invalid YAML: ")


def test_files_over_the_size_limit_are_refused(order: LookupOrder, tmp_path: Path) -> None:
    path = tmp_path / "big.yaml"
    path.write_text("#" * (MAX_FILE_BYTES + 1), encoding="utf-8")
    with pytest.raises(KnownAnswersInvalid):
        load_known_answers(path, order)


# Measuring


def test_each_query_records_its_first_accepted_answer() -> None:
    queries = [
        known("found", answers=("B", "C")),
        known("below-depth", answers=("Z",)),
        known("empty-group", library="mathlib"),
        known("no-group", library="physlib-alpha"),
    ]
    asked: list[tuple[str, bool, int]] = []

    def answer(text: str, maths: bool, depth: int) -> dict[str, Any]:
        asked.append((text, maths, depth))
        return reply({"physlib": ["A", "C", "B"], "mathlib": []})

    results = measure(queries, answer)
    assert asked[0] == ("words for found", False, DEPTH)
    assert [(r.rank, r.found, r.first) for r in results] == [
        (2, "C", "A"),
        (None, None, "A"),
        (None, None, None),
        (None, None, None),
    ]


def test_summary_counts_cutoffs_and_mean_reciprocal_rank() -> None:
    results = [Result(known(str(i)), rank, None, None) for i, rank in enumerate([1, 2, 7, None])]
    assert summary(results) == {
        "queries": 4,
        "found_in_1": 1,
        "found_in_5": 2,
        "found_in_10": 3,
        "mean_reciprocal_rank": round((1 + 1 / 2 + 1 / 7) / 4, 4),
    }
    assert summary([])["mean_reciprocal_rank"] is None


def split_ids() -> tuple[str, str]:
    """An ID that is held out and one that is not."""
    ids = [f"q{i}" for i in range(20)]
    return next(i for i in ids if known(i).held_out), next(i for i in ids if not known(i).held_out)


def test_the_report_keeps_the_splits_apart() -> None:
    held, tuned = split_ids()
    results = [Result(known(held), 1, "A", "A"), Result(known(tuned), None, None, "X")]
    report = report_json(results, INDEX)
    assert (report["kind"], report["depth"], report["index"]) == ("lookup-quality", DEPTH, INDEX)
    assert (report["held_out"]["found_in_1"], report["tuning"]["found_in_1"]) == (1, 0)
    assert report["all"]["queries"] == 2
    assert [row["id"] for row in report["queries"]] == [held, tuned]


def test_the_text_report_lists_tuning_queries_only() -> None:
    held, tuned = split_ids()
    others = [i for i in (f"t{n}" for n in range(40)) if not known(i).held_out][:2]
    queries = [known(held), known(tuned), known(others[0]), known(others[1])]
    results = [
        Result(queries[0], 1, "Secret", "Secret"),
        Result(queries[1], 3, "Name\x1b[31m", "A"),
        Result(queries[2], None, None, "First\x07"),
        Result(queries[3], None, None, None),
    ]
    out = io.StringIO()
    render(report_json(results, INDEX), queries, out)
    text = out.getvalue()
    assert text.startswith("Index sha256:abc, 1,234 declarations, model tiny-test.\n")
    assert "Secret" not in text
    assert held not in text
    assert f"   3  {tuned}  (physlib)  Name [31m\n" in text
    assert f"   -  {others[0]}  (physlib)  first hit: First\n" in text
    assert f"   -  {others[1]}  (physlib)  no hits\n" in text
    assert "Held out  1/1 in the top 1, 1/1 in the top 5, 1/1 in the top 10;" in text


# physrag quality


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("quality"))


@pytest.fixture
def models(world: World, monkeypatch: pytest.MonkeyPatch) -> Models:
    return Models(world, monkeypatch)


def world_queries(world: World) -> Path:
    path = world.root / "known.yaml"
    path.write_text(
        document(
            query(
                id="bracket",
                query="Poisson bracket",
                maths=False,
                library="example",
                answers=["Mechanics.poissonBracket"],
            ),
            query(
                id="boost",
                query="Lorentz boost",
                maths=False,
                library="example",
                answers=["Mechanics.boost"],
            ),
            query(
                id="nothing",
                query="inner product",
                maths=True,
                library="second",
                answers=["Mechanics.inner"],
            ),
        ),
        encoding="utf-8",
    )
    return path


def run_quality(world: World, *extra: str) -> tuple[int, str, str]:
    argv = ["quality", "--index", str(world.index), "--config", str(world.config)]
    args = build_parser().parse_args(
        [*argv, "--order", str(world.order), "--queries", str(world_queries(world)), *extra]
    )
    out, err = io.StringIO(), io.StringIO()
    code = quality_command(args, out, err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.usefixtures("models")
def test_physrag_quality_measures_every_query(world: World) -> None:
    code, out, err = run_quality(world, "--json")
    assert (code, err) == (0, "")
    report = json.loads(out)
    by_id = {row["id"]: row for row in report["queries"]}
    assert by_id["bracket"]["found"] == "Mechanics.poissonBracket"
    assert by_id["boost"]["found"] == "Mechanics.boost"
    assert (by_id["nothing"]["rank"], by_id["nothing"]["first"]) == (None, None)
    assert report["all"]["queries"] == 3
    assert report["reranker"] is None
    code, text, _ = run_quality(world)
    assert code == 0
    assert (
        text.splitlines()[1]
        == f"Rank of the first accepted answer in its library's first {DEPTH} hits."
    )


@pytest.mark.usefixtures("models")
def test_physrag_quality_leaves_out_queries_for_a_library_switched_off(
    world: World, tmp_path: Path
) -> None:
    example, second = cast("list[dict[str, Any]]", ORDER["libraries"])
    switched = tmp_path / "lookup.yaml"
    switched.write_text(
        yaml.safe_dump(
            {
                **ORDER,
                "libraries": [example, {**second, "enabled": False}],
                "mathematics_first": "example",
            }
        ),
        encoding="utf-8",
    )
    code, out, err = run_quality(world, "--json", "--order", str(switched))
    assert code == 0
    assert err == "note: left out 1 queries for libraries switched off in the lookup order\n"
    assert [row["id"] for row in json.loads(out)["queries"]] == ["bracket", "boost"]


@pytest.mark.usefixtures("models")
def test_physrag_quality_can_measure_the_reranker(world: World) -> None:
    code, out, err = run_quality(world, "--json", "--rerank")
    assert (code, err) == (0, "")
    report = json.loads(out)
    assert report["reranker"] == RERANK_MODEL
    by_id = {row["id"]: row for row in report["queries"]}
    assert by_id["boost"]["rank"] == 1
    code, text, _ = run_quality(world, "--rerank")
    assert code == 0
    assert text.splitlines()[1] == f"Re-ranked by {RERANK_MODEL}."


@pytest.mark.usefixtures("models")
def test_physrag_quality_reports_a_bad_file(world: World, tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(document(query(library="nowhere")), encoding="utf-8")
    code, out, err = run_quality(world, "--queries", str(bad))
    assert (code, out) == (1, "")
    assert err.splitlines()[:2] == [
        f"{bad.as_posix()}: invalid",
        "  queries[0].library: the lookup order has no library nowhere",
    ]


@pytest.mark.usefixtures("models")
def test_physrag_quality_reports_an_index_that_fails_while_measuring(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object, **__: object) -> dict[str, Any]:
        raise DenseIndexError("the index went away")

    monkeypatch.setattr(LookupService, "answer", broken)
    code, out, err = run_quality(world)
    assert (code, out, err) == (1, "", "error: the index went away\n")


@pytest.mark.usefixtures("models")
def test_main_runs_physrag_quality(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["quality", "--index", str(tmp_path / "missing"), "--config", str(world.config)]
    assert main([*argv, "--order", str(world.order)]) == 1
    captured = capsys.readouterr()
    assert (captured.out, captured.err.startswith("error: ")) == ("", True)


def test_physrag_quality_needs_the_dense_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "physrag.lookup.service", None)
    assert main(["quality", "--index", "x"]) == 2
    assert capsys.readouterr().err.startswith("physrag quality needs the dense extra;")
