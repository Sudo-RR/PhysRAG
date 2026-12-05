"""The strict reader shared by the registry and the benchmark files. The registry tests
cover YAML aliases, duplicate keys, control characters and file errors through it."""

from __future__ import annotations

import pytest

from physrag.documents import DocumentInvalid, location, parse_json, parse_yaml


def test_yaml_dates_stay_strings() -> None:
    assert parse_yaml("from: 2026-01-01\nat: 2026-01-01T00:00:00Z\n") == {
        "from": "2026-01-01",
        "at": "2026-01-01T00:00:00Z",
    }


def test_yaml_still_reads_numbers_and_booleans() -> None:
    assert parse_yaml("a: 1\nb: true\nc: 1.5\n") == {"a": 1, "b": True, "c": 1.5}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"a": 1, "a": 2}', "duplicate key 'a'"),
        ('{"a": NaN}', "NaN is not JSON"),
        ('{"a": Infinity}', "Infinity is not JSON"),
        ('{"a": ', "invalid JSON"),
    ],
)
def test_json_is_strict(text: str, message: str) -> None:
    with pytest.raises(DocumentInvalid, match=r"^1 problem\(s\) in the manifest$") as raised:
        parse_json(text, "manifest")
    ((problem),) = raised.value.problems
    assert problem.location == "(document)"
    assert message in problem.message


def test_json_is_read() -> None:
    assert parse_json('{"a": [1, "b", null]}') == {"a": [1, "b", None]}


def test_locations() -> None:
    assert location([]) == "(document)"
    assert location(["tasks", 3, "lean_files", "added"]) == "tasks[3].lean_files.added"
