"""External reuse labels (SPECIFICATION §10.1): read, checked and typed.

§10.1 lets an external reuse task be a task in a repository PhysRAG may build, in which
external material is relevant reference. Whether it is needs a person's judgement. The
rules set a seeded share of a source's eligible tasks aside; the generator lists them in
drawing order, each with the reference commit to read; a person records, for each in turn,
whether that commit holds relevant material. Drawing stops at the first unlabelled
candidate, so labels cannot be chosen to suit a result.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from physrag.benchmark.common import text_digest, validator
from physrag.documents import DocumentInvalid, check_document, parse_yaml, read_text
from physrag.registry.checks import Problem

MAX_LABELS_BYTES: Final = 4 * 1024 * 1024
SCHEMA: Final = "labels.schema.json"
WHAT: Final = "reuse labels"


class LabelsInvalid(DocumentInvalid):
    def __init__(self, problems: list[Problem]) -> None:
        super().__init__(problems, WHAT)


@dataclass(frozen=True, slots=True)
class ReuseLabel:
    task: str
    relevant: bool
    modules: tuple[str, ...]
    note: str
    labelled_by: str
    labelled_on: str


@dataclass(frozen=True, slots=True)
class ReuseLabels:
    reference: str
    labels: tuple[ReuseLabel, ...]
    digest: str

    def by_task(self) -> dict[str, ReuseLabel]:
        return {label.task: label for label in self.labels}


def _label(raw: Mapping[str, Any]) -> ReuseLabel:
    return ReuseLabel(
        task=raw["task"],
        relevant=raw["relevant"],
        modules=tuple(raw["modules"]),
        note=raw["note"],
        labelled_by=raw["labelled_by"],
        labelled_on=raw["labelled_on"],
    )


def parse_labels(text: str) -> ReuseLabels:
    """Parse and check labels; raise :class:`LabelsInvalid` listing every problem."""
    try:
        document = parse_yaml(text, WHAT)
        check_document(document, validator(SCHEMA), WHAT)
    except DocumentInvalid as invalid:
        raise LabelsInvalid(list(invalid.problems)) from None
    raw = cast("Mapping[str, Any]", document)
    labels = tuple(_label(label) for label in raw["labels"])
    problems: list[Problem] = []
    seen: set[str] = set()
    for index, label in enumerate(labels):
        where = f"labels[{index}]"
        if label.task in seen:
            problems.append(Problem(where, f"labels {label.task} again"))
        seen.add(label.task)
        if label.relevant and not label.modules:
            problems.append(Problem(where, "a relevant label names the modules that hold it"))
        if not label.relevant and label.modules:
            problems.append(Problem(where, "a label that is not relevant names no modules"))
        try:
            datetime.date.fromisoformat(label.labelled_on)
        except ValueError:
            problems.append(Problem(f"{where}.labelled_on", "is not a real date"))
    if problems:
        raise LabelsInvalid(problems)
    return ReuseLabels(reference=raw["reference"], labels=labels, digest=text_digest(text))


def load_labels(path: Path) -> ReuseLabels:
    try:
        text = read_text(path, MAX_LABELS_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise LabelsInvalid(list(invalid.problems)) from None
    return parse_labels(text)
