"""Benchmark selection rules (SPECIFICATION §10.1): read, checked and typed.

The rules fix, before any result exists, how the benchmark is split in time and which
historical changes are candidate tasks. A manifest records the digest of the rules it was
drawn under. Freezing the rules, and every change after that, is a maintainer's decision.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, cast

from physrag.benchmark.common import text_digest, validator
from physrag.documents import DocumentInvalid, check_document, parse_yaml, read_text
from physrag.registry.checks import Problem

MAX_RULES_BYTES: Final = 64 * 1024
SCHEMA: Final = "rules.schema.json"
WHAT: Final = "benchmark rules"
SPLIT_ORDER: Final = ("train", "development", "test")


class RulesInvalid(DocumentInvalid):
    def __init__(self, problems: list[Problem]) -> None:
        super().__init__(problems, WHAT)


class RulesStatus(StrEnum):
    PROPOSED = "proposed"
    FROZEN = "frozen"


@dataclass(frozen=True, slots=True)
class Split:
    name: str
    start: datetime.date
    end: datetime.date

    def contains(self, day: datetime.date) -> bool:
        return self.start <= day <= self.end

    def to_json(self) -> dict[str, str]:
        return {"name": self.name, "from": self.start.isoformat(), "to": self.end.isoformat()}


@dataclass(frozen=True, slots=True)
class ExternalReuse:
    """Tasks from ``sources`` that a person labels as reusing ``reference`` material count
    toward ``category`` (§10.1). ``set_aside_percent`` of their eligible tasks, chosen by
    seeded hash, are set aside for labelling."""

    category: str
    sources: tuple[str, ...]
    reference: str
    set_aside_percent: int


@dataclass(frozen=True, slots=True)
class TaskRules:
    categories: Mapping[str, str]
    draw: Mapping[str, int]
    max_lean_files: int
    environment_files: tuple[str, ...]
    exclude_authors: tuple[re.Pattern[str], ...]
    exclude_subjects: tuple[re.Pattern[str], ...]
    draw_by_category: Mapping[str, Mapping[str, int]] = field(default_factory=dict)
    external_reuse: ExternalReuse | None = None

    @property
    def drawn_categories(self) -> list[str]:
        """Every category tasks are drawn for, in the order the rules first name them."""
        names = list(dict.fromkeys(self.categories.values()))
        if self.external_reuse is not None and self.external_reuse.category not in names:
            names.append(self.external_reuse.category)
        return names

    def draw_for(self, category: str, split: str) -> int:
        return self.draw_by_category.get(category, {}).get(split, self.draw[split])


@dataclass(frozen=True, slots=True)
class Rules:
    version: int
    status: RulesStatus
    seed: str
    splits: tuple[Split, ...]
    tasks: TaskRules
    digest: str

    @property
    def start(self) -> datetime.date:
        return self.splits[0].start

    def split_for(self, day: datetime.date) -> Split | None:
        return next((split for split in self.splits if split.contains(day)), None)


def _date(text: str, where: str, problems: list[Problem]) -> datetime.date:
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        problems.append(Problem(where, f"{text!r} is not a real date"))
        return datetime.date.min


def _patterns(
    raw: list[str], where: str, flags: int, problems: list[Problem]
) -> tuple[re.Pattern[str], ...]:
    compiled = []
    for index, text in enumerate(raw):
        try:
            compiled.append(re.compile(text, flags))
        except re.error as error:
            problems.append(Problem(f"{where}[{index}]", f"is not a regular expression: {error}"))
    return tuple(compiled)


def _external_reuse(tasks: Mapping[str, Any], problems: list[Problem]) -> ExternalReuse | None:
    raw = tasks.get("external_reuse")
    if raw is None:
        return None
    for index, source in enumerate(raw["sources"]):
        where = f"tasks.external_reuse.sources[{index}]"
        own = tasks["categories"].get(source)
        if own is None:
            problems.append(Problem(where, "is not a source in tasks.categories"))
        elif own == raw["category"]:
            problems.append(Problem(where, f"already counts toward {own}"))
    if raw["reference"] in raw["sources"]:
        problems.append(Problem("tasks.external_reuse.reference", "is also one of its sources"))
    return ExternalReuse(
        category=raw["category"],
        sources=tuple(raw["sources"]),
        reference=raw["reference"],
        set_aside_percent=raw["set_aside_percent"],
    )


def _check_draw_by_category(
    tasks: Mapping[str, Any],
    names: list[str],
    reuse: ExternalReuse | None,
    problems: list[Problem],
) -> None:
    categories = set(tasks["categories"].values())
    if reuse is not None:
        categories.add(reuse.category)
    for category, by_split in tasks.get("draw_by_category", {}).items():
        where = f"tasks.draw_by_category.{category}"
        if category not in categories:
            problems.append(Problem(where, "names a category no task counts toward"))
        for name in by_split:
            if name not in names:
                problems.append(Problem(f"{where}.{name}", "names a split the rules do not have"))


def parse_rules(text: str) -> Rules:
    """Parse and check rules text; raise :class:`RulesInvalid` listing every problem."""
    try:
        document = parse_yaml(text, WHAT)
        check_document(document, validator(SCHEMA), WHAT)
    except DocumentInvalid as invalid:
        raise RulesInvalid(list(invalid.problems)) from None
    raw = cast("Mapping[str, Any]", document)
    problems: list[Problem] = []

    splits = tuple(
        Split(
            name=split["name"],
            start=_date(split["from"], f"splits[{index}].from", problems),
            end=_date(split["to"], f"splits[{index}].to", problems),
        )
        for index, split in enumerate(raw["splits"])
    )
    if problems:
        raise RulesInvalid(problems)
    names = [split.name for split in splits]
    if names != sorted(set(names), key=SPLIT_ORDER.index):
        problems.append(Problem("splits", "must be in the order train, development, test"))
    for index, split in enumerate(splits):
        if split.start > split.end:
            problems.append(Problem(f"splits[{index}]", "ends before it starts"))
        if index and splits[index - 1].end >= split.start:
            problems.append(Problem(f"splits[{index}]", "overlaps the split before it"))

    tasks = raw["tasks"]
    for name in tasks["draw"]:
        if name not in names:
            problems.append(Problem(f"tasks.draw.{name}", "names a split the rules do not have"))
    reuse = _external_reuse(tasks, problems)
    _check_draw_by_category(tasks, names, reuse, problems)
    task_rules = TaskRules(
        categories=dict(tasks["categories"]),
        draw={name: tasks["draw"].get(name, 0) for name in names},
        max_lean_files=tasks["max_lean_files"],
        environment_files=tuple(tasks["environment_files"]),
        exclude_authors=_patterns(tasks["exclude_authors"], "tasks.exclude_authors", 0, problems),
        exclude_subjects=_patterns(
            tasks["exclude_subjects"], "tasks.exclude_subjects", re.IGNORECASE, problems
        ),
        draw_by_category={
            category: dict(by_split)
            for category, by_split in tasks.get("draw_by_category", {}).items()
        },
        external_reuse=reuse,
    )
    if problems:
        raise RulesInvalid(problems)
    return Rules(
        version=raw["version"],
        status=RulesStatus(raw["status"]),
        seed=raw["seed"],
        splits=splits,
        tasks=task_rules,
        digest=text_digest(text),
    )


def load_rules(path: Path) -> Rules:
    try:
        text = read_text(path, MAX_RULES_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise RulesInvalid(list(invalid.problems)) from None
    return parse_rules(text)
