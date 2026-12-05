"""Benchmark query sets (SPECIFICATION §10.1): read, checked and typed."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast

from physrag.benchmark.common import text_digest, validator
from physrag.documents import DocumentInvalid, check_document, parse_yaml, read_text
from physrag.registry.checks import Problem

MAX_QUERY_SET_BYTES: Final = 8 * 1024 * 1024
SCHEMA: Final = "queries.schema.json"
WHAT: Final = "query set"


class QuerySetInvalid(DocumentInvalid):
    def __init__(self, problems: list[Problem]) -> None:
        super().__init__(problems, WHAT)


@dataclass(frozen=True, slots=True)
class Label:
    source: str
    name: str
    grade: int


@dataclass(frozen=True, slots=True)
class Query:
    id: str
    text: str
    origin: str
    sources: tuple[str, ...] | None
    strata: tuple[str, ...]
    answerable: bool | None
    labels: tuple[Label, ...]


@dataclass(frozen=True, slots=True)
class QuerySet:
    id: str
    purpose: str
    split: str | None
    queries: tuple[Query, ...]
    digest: str


def _query(raw: Mapping[str, Any]) -> Query:
    return Query(
        id=raw["id"],
        text=raw["text"],
        origin=raw["origin"],
        sources=tuple(raw["sources"]) if "sources" in raw else None,
        strata=tuple(raw.get("strata", ())),
        answerable=raw.get("answerable"),
        labels=tuple(
            Label(label["source"], label["name"], label["grade"]) for label in raw.get("labels", ())
        ),
    )


def parse_query_set(text: str) -> QuerySet:
    """Parse and check a query set; raise :class:`QuerySetInvalid` listing every problem."""
    try:
        document = parse_yaml(text, WHAT)
        check_document(document, validator(SCHEMA), WHAT)
    except DocumentInvalid as invalid:
        raise QuerySetInvalid(list(invalid.problems)) from None
    raw = cast("Mapping[str, Any]", document)
    queries = tuple(_query(query) for query in raw["queries"])
    problems: list[Problem] = []
    seen: set[str] = set()
    for index, query in enumerate(queries):
        where = f"queries[{index}]"
        if query.id in seen:
            problems.append(Problem(where, f"repeats query ID {query.id}"))
        seen.add(query.id)
        if raw["purpose"] == "smoke" and query.labels:
            problems.append(Problem(where, "a smoke set is never scored, so it has no labels"))
        if raw["purpose"] == "evaluation":
            if not query.strata or query.answerable is None:
                problems.append(Problem(where, "an evaluation query needs strata and answerable"))
            elif query.answerable != bool(query.labels):
                problems.append(
                    Problem(where, "an answerable query needs labels; an unanswerable one, none")
                )
    if problems:
        raise QuerySetInvalid(problems)
    return QuerySet(
        id=raw["id"],
        purpose=raw["purpose"],
        split=raw.get("split"),
        queries=queries,
        digest=text_digest(text),
    )


def load_query_set(path: Path) -> QuerySet:
    try:
        text = read_text(path, MAX_QUERY_SET_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise QuerySetInvalid(list(invalid.problems)) from None
    return parse_query_set(text)
