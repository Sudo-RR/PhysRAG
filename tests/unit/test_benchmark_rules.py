from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.benchmark.common import load_schema, text_digest
from physrag.benchmark.rules import (
    MAX_RULES_BYTES,
    ExternalReuse,
    RulesInvalid,
    RulesStatus,
    load_rules,
    parse_rules,
)
from support.benchmark import rules_document

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMITTED = REPO_ROOT / "benchmarks" / "rules" / "v1.yaml"


def problems_in(document: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(RulesInvalid) as raised:
        parse_rules(yaml.safe_dump(document))
    return [(problem.location, problem.message) for problem in raised.value.problems]


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema("rules.schema.json"))


def test_committed_rules_are_valid_and_proposed() -> None:
    rules = load_rules(COMMITTED)
    assert rules.version == 1
    # Freezing the rules is the maintainer's decision (SPECIFICATION §9.2).
    assert rules.status is RulesStatus.PROPOSED
    assert [split.name for split in rules.splits] == ["train", "development", "test"]
    assert rules.start == datetime.date(2025, 12, 1)
    assert rules.tasks.categories == {
        "physlib": "physics",
        "mathlib": "mathematics",
        "tauceti": "external",
    }
    assert rules.digest == text_digest(COMMITTED.read_text(encoding="utf-8"))
    assert rules.tasks.external_reuse == ExternalReuse("external", ("physlib",), "tauceti", 50)
    assert [rules.tasks.draw_for("external", name) for name in ("development", "test")] == [10, 50]
    assert [rules.tasks.draw_for("physics", name) for name in ("development", "test")] == [50, 150]


def test_rules_are_parsed() -> None:
    rules = parse_rules(yaml.safe_dump(rules_document()))
    assert rules.seed == "test-seed-0001"
    assert rules.tasks.draw == {"train": 0, "development": 2, "test": 3}
    assert rules.split_for(datetime.date(2026, 2, 28)) is rules.splits[1]
    assert rules.split_for(datetime.date(2026, 4, 1)) is None
    assert rules.tasks.exclude_subjects[0].match("revert something")
    assert rules.tasks.exclude_authors[0].search("dependabot[bot]")


def with_reuse(document: dict[str, Any], **changes: Any) -> None:
    document["tasks"]["categories"]["other"] = "external"
    document["tasks"]["external_reuse"] = {
        "category": "external",
        "sources": ["example"],
        "reference": "other",
        "set_aside_percent": 50,
        **changes,
    }


def test_external_reuse_and_draws_by_category_are_parsed() -> None:
    document = rules_document()
    with_reuse(document, category="mathematics")
    document["tasks"]["draw_by_category"] = {"mathematics": {"test": 1}, "external": {"train": 4}}
    tasks = parse_rules(yaml.safe_dump(document)).tasks
    assert tasks.external_reuse == ExternalReuse("mathematics", ("example",), "other", 50)
    # A reuse category that none of the sources counts toward is drawn last.
    assert tasks.drawn_categories == ["physics", "external", "mathematics"]
    assert (
        tasks.draw_for("mathematics", "test"),
        tasks.draw_for("mathematics", "development"),
    ) == (1, 2)
    assert tasks.draw_for("external", "train") == 4
    plain = parse_rules(yaml.safe_dump(rules_document())).tasks
    assert (plain.external_reuse, plain.draw_by_category) == (None, {})
    assert plain.drawn_categories == ["physics"]


def test_the_digest_ignores_line_endings() -> None:
    text = yaml.safe_dump(rules_document())
    assert parse_rules(text).digest == parse_rules(text.replace("\n", "\r\n")).digest
    assert parse_rules(text).digest != parse_rules(text + "# changed\n").digest


def test_splits_may_leave_a_gap_but_not_overlap() -> None:
    document = rules_document()
    document["splits"][1]["from"] = "2026-02-10"
    assert parse_rules(yaml.safe_dump(document)).split_for(datetime.date(2026, 2, 5)) is None


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            lambda d: d["splits"][1].update({"from": "2026-01-15"}),
            [("splits[1]", "overlaps the split before it")],
        ),
        (
            lambda d: d["splits"][0].update({"to": "2025-12-01"}),
            [("splits[0]", "ends before it starts")],
        ),
        (
            lambda d: d["splits"].reverse(),
            [
                ("splits", "must be in the order train, development, test"),
                ("splits[1]", "overlaps the split before it"),
                ("splits[2]", "overlaps the split before it"),
            ],
        ),
        (
            lambda d: d["splits"][2].update({"to": "2026-02-30"}),
            [("splits[2].to", "'2026-02-30' is not a real date")],
        ),
        (
            lambda d: d.update(splits=d["splits"][:2]),
            [("tasks.draw.test", "names a split the rules do not have")],
        ),
        (
            lambda d: d["tasks"]["exclude_subjects"].append("(unclosed"),
            [("tasks.exclude_subjects[2]", "is not a regular expression: ")],
        ),
        (
            lambda d: with_reuse(d, sources=["absent", "other"], reference="example"),
            [
                ("tasks.external_reuse.sources[0]", "is not a source in tasks.categories"),
                ("tasks.external_reuse.sources[1]", "already counts toward external"),
            ],
        ),
        (
            lambda d: with_reuse(d, category="physics", reference="example"),
            [
                ("tasks.external_reuse.sources[0]", "already counts toward physics"),
                ("tasks.external_reuse.reference", "is also one of its sources"),
            ],
        ),
        (
            lambda d: d["tasks"].update(draw_by_category={"mathematics": {"test": 1}}),
            [("tasks.draw_by_category.mathematics", "names a category no task counts toward")],
        ),
        (
            lambda d: (
                d.update(splits=d["splits"][:2]),
                d["tasks"].update(draw={}, draw_by_category={"physics": {"test": 1}}),
            ),
            [("tasks.draw_by_category.physics.test", "names a split the rules do not have")],
        ),
    ],
)
def test_cross_field_rules(change: Any, expected: list[tuple[str, str]]) -> None:
    document = rules_document()
    change(document)
    found = problems_in(document)
    assert [location for location, _ in found] == [location for location, _ in expected]
    assert all(
        message.startswith(prefix)
        for (_, message), (_, prefix) in zip(found, expected, strict=True)
    )


def test_rules_may_omit_a_split() -> None:
    document = rules_document()
    document["splits"] = document["splits"][1:]
    rules = parse_rules(yaml.safe_dump(document))
    assert [split.name for split in rules.splits] == ["development", "test"]
    assert rules.tasks.draw == {"development": 2, "test": 3}


@pytest.mark.parametrize(
    ("change", "location"),
    [
        (lambda d: d.update(status="accepted"), "status"),
        (lambda d: d.update(seed="short"), "seed"),
        (lambda d: d["splits"][0].update(name="validation"), "splits[0].name"),
        (
            lambda d: d["tasks"]["categories"].update(example="chemistry"),
            "tasks.categories.example",
        ),
        (lambda d: d["tasks"]["draw"].update(dev=1), "tasks.draw"),
        (lambda d: d["tasks"]["environment_files"].append("../x"), "tasks.environment_files[2]"),
        (lambda d: d["tasks"].update(extra=True), "tasks"),
        (lambda d: with_reuse(d, set_aside_percent=100), "tasks.external_reuse.set_aside_percent"),
        (lambda d: with_reuse(d, sources=[]), "tasks.external_reuse.sources"),
        (
            lambda d: d["tasks"].update(draw_by_category={"chemistry": {"test": 1}}),
            "tasks.draw_by_category",
        ),
        (
            lambda d: d["tasks"].update(draw_by_category={"physics": {}}),
            "tasks.draw_by_category.physics",
        ),
    ],
)
def test_schema_violations_name_the_field(change: Any, location: str) -> None:
    document = rules_document()
    change(document)
    assert [found for found, _ in problems_in(document)] == [location]


def test_control_characters_are_refused() -> None:
    document = rules_document()
    document["tasks"]["exclude_subjects"].append("Bump\n")
    assert ("tasks.exclude_subjects[2]", "contains a control character, such as a newline") in (
        problems_in(document)
    )


def test_unreadable_files_are_reported(tmp_path: Path) -> None:
    with pytest.raises(RulesInvalid, match="benchmark rules") as raised:
        load_rules(tmp_path / "absent.yaml")
    assert raised.value.problems[0].message.startswith("cannot be read")
    big = tmp_path / "big.yaml"
    big.write_bytes(b"#" * (MAX_RULES_BYTES + 1))
    with pytest.raises(RulesInvalid) as raised:
        load_rules(big)
    assert "byte limit" in raised.value.problems[0].message
