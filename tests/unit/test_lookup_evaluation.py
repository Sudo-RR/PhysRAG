"""benchmarks/lookup-evaluation-v1.yaml: the lookup's evaluation, whose files must not change
once a maintainer freezes it."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
RECORD = REPO_ROOT / "benchmarks" / "lookup-evaluation-v1.yaml"


@pytest.fixture(scope="module")
def record() -> dict[str, Any]:
    loaded = yaml.safe_load(RECORD.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_the_record_is_proposed_or_frozen(record: dict[str, Any]) -> None:
    assert record["version"] == 1
    assert record["status"] in {"proposed", "frozen"}


def test_every_query_file_is_listed_with_its_digest(record: dict[str, Any]) -> None:
    listed = {entry["path"]: entry["sha256"] for entry in record["queries"]}
    committed = {"benchmarks/known-answers.yaml"} | {
        path.relative_to(REPO_ROOT).as_posix()
        for path in (REPO_ROOT / "benchmarks" / "query-sets").glob("*.yaml")
    }
    assert set(listed) == committed
    for path, recorded in listed.items():
        assert hashlib.sha256((REPO_ROOT / path).read_bytes()).hexdigest() == recorded, path


def test_the_index_is_named_by_its_digest_and_full_commits(record: dict[str, Any]) -> None:
    index = record["index"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", index["digest"])
    assert set(index["commits"]) == {"physlib", "mathlib"}
    assert all(re.fullmatch(r"[0-9a-f]{40}", commit) for commit in index["commits"].values())


def test_the_counts_in_the_record_match_the_files(record: dict[str, Any]) -> None:
    order = load_order(
        REPO_ROOT / "config" / "lookup.yaml",
        load_registry(REPO_ROOT / "config" / "sources.yaml"),
    )
    queries = [
        query
        for entry in record["queries"]
        for query in load_known_answers(REPO_ROOT / entry["path"], order)
    ]
    held = sum(query.held_out for query in queries)
    assert f"{held} of the {len(queries):,}" in RECORD.read_text(encoding="utf-8")
