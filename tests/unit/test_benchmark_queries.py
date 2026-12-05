from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.benchmark.common import load_schema, text_digest
from physrag.benchmark.queries import (
    MAX_QUERY_SET_BYTES,
    Label,
    QuerySetInvalid,
    load_query_set,
    parse_query_set,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE = REPO_ROOT / "benchmarks" / "queries" / "smoke.yaml"


def evaluation_set() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "dev-v1",
        "purpose": "evaluation",
        "split": "development",
        "queries": [
            {
                "id": "q1",
                "text": "Poisson bracket of two observables",
                "origin": "a textbook chapter",
                "sources": ["physlib"],
                "strata": ["natural_language"],
                "answerable": True,
                "labels": [{"source": "physlib", "name": "poissonBracket", "grade": 3}],
            },
            {
                "id": "q2",
                "text": "a theorem PhysLib does not have",
                "origin": "written to have no answer",
                "strata": ["absent_or_incompatible"],
                "answerable": False,
            },
        ],
    }


def problems_in(document: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(QuerySetInvalid) as raised:
        parse_query_set(yaml.safe_dump(document))
    return [(problem.location, problem.message) for problem in raised.value.problems]


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema("queries.schema.json"))


def test_the_committed_smoke_set_is_valid() -> None:
    smoke = load_query_set(SMOKE)
    assert smoke.purpose == "smoke"
    assert smoke.split is None
    assert len(smoke.queries) == 7
    assert all(not query.labels for query in smoke.queries)
    assert smoke.digest == text_digest(SMOKE.read_text(encoding="utf-8"))


def test_an_evaluation_set_is_parsed() -> None:
    parsed = parse_query_set(yaml.safe_dump(evaluation_set()))
    first, second = parsed.queries
    assert parsed.split == "development"
    assert first.sources == ("physlib",)
    assert first.labels == (Label("physlib", "poissonBracket", 3),)
    assert (second.sources, second.answerable, second.labels) == (None, False, ())


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda d: d["queries"].append(copy.deepcopy(d["queries"][0])),
            [("queries[2]", "repeats query ID q1")],
        ),
        (
            lambda d: d["queries"][0].pop("strata"),
            [("queries[0]", "an evaluation query needs strata and answerable")],
        ),
        (
            lambda d: d["queries"][1].pop("answerable"),
            [("queries[1]", "an evaluation query needs strata and answerable")],
        ),
        (
            lambda d: d["queries"][0].pop("labels"),
            [("queries[0]", "an answerable query needs labels; an unanswerable one, none")],
        ),
        (
            lambda d: d["queries"][1].update(labels=[{"source": "x", "name": "y", "grade": 1}]),
            [("queries[1]", "an answerable query needs labels; an unanswerable one, none")],
        ),
        (
            lambda d: (d.update(purpose="smoke"), d.pop("split")),
            [("queries[0]", "a smoke set is never scored, so it has no labels")],
        ),
    ],
)
def test_cross_field_rules(change: Any, expected: list[tuple[str, str]]) -> None:
    document = evaluation_set()
    change(document)
    assert problems_in(document) == expected


@pytest.mark.parametrize(
    ("change", "location"),
    [
        (lambda d: d.pop("split"), "(document)"),
        (lambda d: d.update(purpose="smoke"), "(document)"),
        (lambda d: d["queries"][0].update(strata=["vibes"]), "queries[0].strata[0]"),
        (lambda d: d["queries"][0]["labels"][0].update(grade=4), "queries[0].labels[0].grade"),
        (lambda d: d["queries"][0].update(sources=["Bad-ID"]), "queries[0].sources[0]"),
        (lambda d: d.update(queries=[]), "queries"),
    ],
)
def test_schema_violations_name_the_field(change: Any, location: str) -> None:
    document = evaluation_set()
    change(document)
    assert location in [found for found, _ in problems_in(document)]


def test_control_characters_are_refused() -> None:
    document = evaluation_set()
    document["queries"][0]["text"] = "Poisson\x1b[2J bracket"
    assert problems_in(document) == [
        ("queries[0].text", "contains a control character, such as a newline")
    ]


def test_unreadable_files_are_reported(tmp_path: Path) -> None:
    with pytest.raises(QuerySetInvalid, match="query set") as raised:
        load_query_set(tmp_path / "absent.yaml")
    assert raised.value.problems[0].message.startswith("cannot be read")
    big = tmp_path / "big.yaml"
    big.write_bytes(b"#" * (MAX_QUERY_SET_BYTES + 1))
    with pytest.raises(QuerySetInvalid) as raised:
        load_query_set(big)
    assert "byte limit" in raised.value.problems[0].message
