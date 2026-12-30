"""Measure the lookup against queries with known answers.

A known-answer file (``benchmarks/known-answers.yaml``) lists queries in words. Each names
the library whose group should hold its answer, and every declaration that would satisfy
it. ``physrag quality`` runs each query and records where the first accepted answer ranks
in that library's group, or that it is not in the first :data:`DEPTH` hits.

The maintainer asked for this on 8 December 2026, to tell whether a change to the ranking
helps. It is not the evaluation program of SPECIFICATION §10, which ADR 0005 dropped: one
author wrote the queries, so the figures describe this set only.

Half the queries are held out from tuning, by a rule fixed before any measurement: a query
is held out when the first byte of SHA-256 of its ID is odd. The text report lists each
tuning query's rank, and only the held-out queries' totals.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Final, TextIO, cast

from jsonschema import Draft202012Validator

from physrag.benchmark.common import clean
from physrag.documents import DocumentInvalid, check_document, parse_yaml, read_text
from physrag.lookup.order import LookupOrder
from physrag.registry.checks import Problem

MAX_FILE_BYTES: Final = 1024 * 1024
SCHEMA_RESOURCE: Final = "known_answers.schema.json"
WHAT: Final = "known-answer file"
DEPTH: Final = 10
"""Hits asked of each library: an answer ranked below this counts as not found."""
CUTOFFS: Final = (1, 5, 10)
SCHEMA_VERSION: Final = 1

Answerer = Callable[[str, bool, int], Mapping[str, Any]]
"""Answers ``(query, maths, per_library)`` with the JSON of ``physrag lookup --json``."""


class KnownAnswersInvalid(DocumentInvalid):
    """The known-answer file could not be read, or it broke at least one rule."""

    def __init__(self, problems: list[Problem]) -> None:
        super().__init__(problems, WHAT)


@dataclass(frozen=True, slots=True)
class KnownAnswer:
    id: str
    query: str
    maths: bool
    library: str
    answers: tuple[str, ...]

    @property
    def held_out(self) -> bool:
        """Whether this query is kept out of tuning: the first byte of SHA-256 of its ID
        is odd."""
        return hashlib.sha256(self.id.encode("utf-8")).digest()[0] % 2 == 1


@dataclass(frozen=True, slots=True)
class Result:
    known: KnownAnswer
    rank: int | None
    """The first accepted answer's rank in its library's group, or None below DEPTH."""
    found: str | None
    """That answer's name."""
    first: str | None
    """The group's first hit, for reading a miss."""


def load_schema() -> dict[str, Any]:
    """The committed JSON Schema for known-answer files."""
    text = files("physrag.lookup").joinpath(SCHEMA_RESOURCE).read_text(encoding="utf-8")
    return cast("dict[str, Any]", json.loads(text))


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def _problems(known: Sequence[KnownAnswer], order: LookupOrder) -> list[Problem]:
    problems: list[Problem] = []
    libraries = {library.id for library in (*order.libraries, *order.off)}
    seen: set[str] = set()
    for index, query in enumerate(known):
        where = f"queries[{index}]"
        if query.id in seen:
            problems.append(Problem(f"{where}.id", f"query {query.id} again"))
        seen.add(query.id)
        if query.library not in libraries:
            problems.append(
                Problem(f"{where}.library", f"the lookup order has no library {query.library}")
            )
        if len(set(query.answers)) != len(query.answers):
            problems.append(Problem(f"{where}.answers", "an answer appears twice"))
    return problems


def parse_known_answers(text: str, order: LookupOrder) -> tuple[KnownAnswer, ...]:
    """Parse a known-answer file and check it against the lookup order; raise
    :class:`KnownAnswersInvalid` listing every problem."""
    try:
        document = parse_yaml(text, WHAT)
        check_document(document, _validator(), WHAT)
    except DocumentInvalid as invalid:
        raise KnownAnswersInvalid(list(invalid.problems)) from None
    raw = cast("Mapping[str, Any]", document)
    known = tuple(
        KnownAnswer(
            id=query["id"],
            query=query["query"],
            maths=query["maths"],
            library=query["library"],
            answers=tuple(query["answers"]),
        )
        for query in raw["queries"]
    )
    problems = _problems(known, order)
    if problems:
        raise KnownAnswersInvalid(problems)
    return known


def load_known_answers(path: Path, order: LookupOrder) -> tuple[KnownAnswer, ...]:
    """Read a known-answer file, at most :data:`MAX_FILE_BYTES`, and check it."""
    try:
        text = read_text(path, MAX_FILE_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise KnownAnswersInvalid(list(invalid.problems)) from None
    return parse_known_answers(text, order)


def measure(known: Sequence[KnownAnswer], answer: Answerer) -> list[Result]:
    """Run every query, asking each library for :data:`DEPTH` hits."""
    results = []
    for query in known:
        reply = answer(query.query, query.maths, DEPTH)
        hits: list[Mapping[str, Any]] = next(
            (group["hits"] for group in reply["groups"] if group["library"] == query.library),
            [],
        )
        accepted = set(query.answers)
        first_found = next((hit for hit in hits if hit["name"] in accepted), None)
        results.append(
            Result(
                known=query,
                rank=None if first_found is None else int(first_found["rank"]),
                found=None if first_found is None else str(first_found["name"]),
                first=str(hits[0]["name"]) if hits else None,
            )
        )
    return results


def summary(results: Sequence[Result]) -> dict[str, Any]:
    """How many queries found an answer within each cutoff, and the mean reciprocal rank
    (0 for a query whose answer is below :data:`DEPTH`)."""
    count = len(results)
    found = {
        f"found_in_{cutoff}": sum(1 for r in results if r.rank is not None and r.rank <= cutoff)
        for cutoff in CUTOFFS
    }
    reciprocal = sum(1 / r.rank for r in results if r.rank is not None)
    return {
        "queries": count,
        **found,
        "mean_reciprocal_rank": round(reciprocal / count, 4) if count else None,
    }


def report_json(
    results: Sequence[Result],
    index: Mapping[str, Any],
    reranker: str | None = None,
    overlay: Mapping[str, Any] | None = None,
    graph: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The whole measurement as a JSON document: totals per split, and every query.
    ``reranker`` names the model that reordered the hits, if one did, ``overlay``
    describes the Physlib-used Mathlib overlay that lifted some, if one did, and ``graph``
    the graph ranking, if one was used."""
    tuning = [r for r in results if not r.known.held_out]
    held_out = [r for r in results if r.known.held_out]
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "lookup-quality",
        "depth": DEPTH,
        "index": dict(index),
        "reranker": reranker,
        "overlay": None if overlay is None else dict(overlay),
        "graph": None if graph is None else dict(graph),
        "tuning": summary(tuning),
        "held_out": summary(held_out),
        "all": summary(results),
        "queries": [
            {
                "id": r.known.id,
                "held_out": r.known.held_out,
                "library": r.known.library,
                "rank": r.rank,
                "found": r.found,
                "first": r.first,
            }
            for r in results
        ],
    }


def _totals_line(name: str, totals: Mapping[str, Any]) -> str:
    count = totals["queries"]
    parts = [f"{totals[f'found_in_{cutoff}']}/{count} in the top {cutoff}" for cutoff in CUTOFFS]
    mrr = totals["mean_reciprocal_rank"]
    return f"{name:9} {', '.join(parts)}; mean reciprocal rank {mrr}"


def render(report: Mapping[str, Any], known: Sequence[KnownAnswer], out: TextIO) -> None:
    """Totals for each split, then each tuning query's rank. Held-out queries show only in
    the totals."""
    index = report["index"]
    out.write(
        f"Index {clean(str(index['digest']))}, {int(index['count']):,} declarations, "
        f"model {clean(str(index['model']))}.\n"
    )
    if report["reranker"] is not None:
        out.write(f"Re-ranked by {clean(str(report['reranker']))}.\n")
    graph = report.get("graph")
    if graph is not None:
        out.write(
            f"Ranked with graph {clean(str(graph['graph']))[:19]}: what the first "
            f"{graph['seeds']} hits name in their statements lifted by up to {graph['weight']} "
            f"in {', '.join(clean(str(x)) for x in graph['libraries'])}.\n"
        )
    overlay = report["overlay"]
    if overlay is not None:
        out.write(
            f"Mathlib that Physlib {clean(str(overlay['physlib']))[:12]} uses lifted by up to "
            f"{overlay['weight']}: {int(overlay['declarations']):,} declarations.\n"
        )
    out.write(f"Rank of the first accepted answer in its library's first {DEPTH} hits.\n\n")
    out.write(_totals_line("Tuning", report["tuning"]) + "\n")
    out.write(_totals_line("Held out", report["held_out"]) + "\n")
    out.write(_totals_line("All", report["all"]) + "\n\n")
    by_id = {query.id: query for query in known}
    out.write("Tuning queries:\n")
    for row in report["queries"]:
        if row["held_out"]:
            continue
        if row["rank"] is not None:
            rank, detail = str(row["rank"]), clean(str(row["found"]))
        elif row["first"] is not None:
            rank, detail = "-", f"first hit: {clean(str(row['first']))}"
        else:
            rank, detail = "-", "no hits"
        out.write(f"  {rank:>2}  {row['id']}  ({by_id[row['id']].library})  {detail}\n")
