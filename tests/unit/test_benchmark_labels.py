from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.benchmark.common import load_schema, text_digest
from physrag.benchmark.labels import (
    MAX_LABELS_BYTES,
    LabelsInvalid,
    ReuseLabel,
    load_labels,
    parse_labels,
)
from physrag.benchmark.rules import load_rules

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMITTED = REPO_ROOT / "benchmarks" / "labels" / "external-reuse.yaml"
RULES = REPO_ROOT / "benchmarks" / "rules" / "v1.yaml"


def label(task: str = "physlib-0123456789ab", **changes: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "task": task,
        "relevant": True,
        "modules": ["TauCeti.Algebra.Basic"],
        "note": "Uses the reference's group cohomology API.",
        "labelled_by": "A Reviewer",
        "labelled_on": "2026-12-04",
    }
    entry.update(changes)
    return entry


def document(*labels: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "reference": "tauceti", "labels": list(labels)}


def problems_in(raw: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(LabelsInvalid) as raised:
        parse_labels(yaml.safe_dump(raw))
    return [(problem.location, problem.message) for problem in raised.value.problems]


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema("labels.schema.json"))


def test_committed_labels_are_valid_and_match_the_rules() -> None:
    labels = load_labels(COMMITTED)
    reuse = load_rules(RULES).tasks.external_reuse
    assert reuse is not None
    assert labels.reference == reuse.reference
    assert labels.digest == text_digest(COMMITTED.read_text(encoding="utf-8"))


def test_labels_are_parsed() -> None:
    text = yaml.safe_dump(
        document(
            label(),
            label("physlib-ba9876543210", relevant=False, modules=[], note="Nothing there."),
        )
    )
    labels = parse_labels(text)
    assert labels.reference == "tauceti"
    assert labels.digest == text_digest(text)
    assert labels.by_task()["physlib-ba9876543210"] == ReuseLabel(
        "physlib-ba9876543210", False, (), "Nothing there.", "A Reviewer", "2026-12-04"
    )
    assert labels.by_task()["physlib-0123456789ab"].modules == ("TauCeti.Algebra.Basic",)


def test_cross_field_rules() -> None:
    raw = document(
        label(),
        label(),
        label("physlib-111111111111", modules=[]),
        label("physlib-222222222222", relevant=False),
        label("physlib-333333333333", labelled_on="2026-02-30"),
    )
    assert problems_in(raw) == [
        ("labels[1]", "labels physlib-0123456789ab again"),
        ("labels[2]", "a relevant label names the modules that hold it"),
        ("labels[3]", "a label that is not relevant names no modules"),
        ("labels[4].labelled_on", "is not a real date"),
    ]


@pytest.mark.parametrize(
    ("change", "location"),
    [
        (lambda d: d.update(reference="Tau Ceti"), "reference"),
        (lambda d: d["labels"][0].update(task="physlib-xyz"), "labels[0].task"),
        (lambda d: d["labels"][0].update(modules=["../etc"]), "labels[0].modules[0]"),
        (lambda d: d["labels"][0].update(note=""), "labels[0].note"),
        (lambda d: d["labels"][0].update(labelled_on="4 Dec 2026"), "labels[0].labelled_on"),
        (lambda d: d["labels"][0].pop("labelled_by"), "labels[0]"),
    ],
)
def test_schema_violations_name_the_field(change: Any, location: str) -> None:
    raw = document(label())
    change(raw)
    assert [found for found, _ in problems_in(raw)] == [location]


def test_control_characters_are_refused() -> None:
    raw = document(label(note="fine\x1b[2J"))
    assert [location for location, _ in problems_in(raw)] == ["labels[0].note"]


def test_unreadable_files_are_reported(tmp_path: Path) -> None:
    with pytest.raises(LabelsInvalid, match="reuse labels") as raised:
        load_labels(tmp_path / "absent.yaml")
    assert raised.value.problems[0].message.startswith("cannot be read")
    big = tmp_path / "big.yaml"
    big.write_bytes(b"#" * (MAX_LABELS_BYTES + 1))
    with pytest.raises(LabelsInvalid) as raised:
        load_labels(big)
    assert "byte limit" in raised.value.problems[0].message
