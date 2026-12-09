"""Oracle routing: how the lookup would rank if it knew which branch of the hierarchy holds
each query's answer (docs/lookup.md, "Routing by hierarchy").

A diagnostic, never a score of the lookup: the oracle reads the answers. It bounds what a
router that sends a query to the right branch could gain, before any router is built.

For each tuning query of known-answer files, and each level of
:mod:`physrag.lookup.hierarchy`, the branch is every row that shares a label at that level
with one of the query's accepted answers in its library. If none of them has a label there,
the branch is the query's library, and the query is counted as a fallback. Within the
branch, rows are ranked as the lookup ranks a library's rows: the :data:`CANDIDATES` most
similar to the query by the index's model, reordered by the namespace boost. At the
library level this is the lookup itself. The report gives where the first accepted answer
ranks, or that it is not among the branch's first :data:`CANDIDATES`.

Held-out queries are never measured. The oracle is for deciding whether routing is worth
building, which is a choice that tuning queries should settle.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TextIO

import numpy as np
from numpy.typing import NDArray

from physrag.benchmark.common import clean
from physrag.dense.commands import index_model, query_embedder
from physrag.dense.embed import Vectors
from physrag.dense.index import BLOCK_ROWS, DenseIndex, DenseIndexError, Hit
from physrag.dense.models import ModelError
from physrag.dense.store import StoreError, live_index
from physrag.lookup.engine import CANDIDATES, Lookup, LookupFailed, index_json, namespace_first
from physrag.lookup.hierarchy import LEVELS, LIBRARY, Labels, api_map_directories, label_rows
from physrag.lookup.order import LookupOrder
from physrag.lookup.quality import KnownAnswer
from physrag.lookup.sets import SNAPSHOT_CACHE, SetsFailed, list_api_maps
from physrag.registry.models import Source
from physrag.resolve.git import GitError, RemoteCache

SCHEMA_VERSION: Final = 1
CUTOFFS: Final = (1, 5, 10, 20, 50, 100, CANDIDATES)
MRR_DEPTH: Final = 10
"""Ranks below this add nothing to the mean reciprocal rank, as in ``physrag quality``."""
NO_LABEL: Final = -1


@dataclass(frozen=True, slots=True)
class Routed:
    rank: int | None
    """The first accepted answer's rank in the branch, or None below CANDIDATES."""
    rows: int
    """How many rows the branch holds."""
    fallback: bool
    """No accepted answer has a label at this level, so the branch is the library."""


@dataclass(frozen=True, slots=True)
class Measured:
    file: str
    known: KnownAnswer
    levels: Mapping[str, Routed]


class Branches:
    """Each level's labels as integer codes, one per row, :data:`NO_LABEL` for none."""

    def __init__(self, labels: Labels) -> None:
        self.codes: dict[str, NDArray[np.int32]] = {}
        self.tables: dict[str, dict[str, int]] = {}
        for level, row_labels in labels.items():
            table: dict[str, int] = {}
            self.codes[level] = np.fromiter(
                (
                    NO_LABEL if label is None else table.setdefault(label, len(table))
                    for label in row_labels
                ),
                dtype=np.int32,
                count=len(row_labels),
            )
            self.tables[level] = table

    def of(self, level: str, rows: Collection[int]) -> NDArray[np.bool_] | None:
        """Every row that shares a label at ``level`` with one of ``rows``, or None if none
        of them has a label there."""
        codes = self.codes[level]
        wanted = np.unique(codes[np.fromiter(rows, dtype=np.intp, count=len(rows))])
        wanted = wanted[wanted != NO_LABEL]
        if not len(wanted):
            return None
        return np.isin(codes, wanted)

    def labelled(self, level: str, label: str) -> NDArray[np.bool_]:
        """Every row with ``label`` at ``level``; none if no row has it."""
        code = self.tables[level].get(label)
        if code is None:
            return np.zeros(len(self.codes[level]), dtype=np.bool_)
        found: NDArray[np.bool_] = self.codes[level] == code
        return found


def libraries_of_rows(lookup: Lookup) -> list[str]:
    """Each row's library, or ``""`` for a row that no library serves."""
    libraries = [""] * len(lookup.index.rows)
    for library in lookup.order.libraries:
        for low, high in lookup.spans(library.id):
            libraries[low:high] = [library.id] * (high - low)
    return libraries


def similarities(lookup: Lookup, vector: Vectors) -> NDArray[np.float32]:
    """The query vector's similarity to every row a library serves, computed block by block
    as the lookup computes it; ``-inf`` for every other row."""
    scores = np.full(len(lookup.index.rows), -np.inf, dtype=np.float32)
    for library in lookup.order.libraries:
        for low, high in lookup.spans(library.id):
            for start in range(low, high, BLOCK_ROWS):
                end = min(start + BLOCK_ROWS, high)
                block = np.asarray(lookup.index.vectors[start:end])
                scores[start:end] = (block @ vector.T)[:, 0]
    return scores


def branch_rank(
    scores: NDArray[np.float32],
    branch: NDArray[np.bool_],
    accepted: Collection[int],
    name: Callable[[int], str],
) -> int | None:
    """The rank of the first of the ``accepted`` rows among the ``branch``'s rows, ranked as
    the lookup ranks a library's: its :data:`CANDIDATES` best by similarity, ties broken by
    row, then reordered by the namespace boost. None if no accepted row is among them."""
    rows = np.flatnonzero(branch)
    found = scores[rows]
    if len(rows) > CANDIDATES:
        cut = len(rows) - CANDIDATES
        keep = found >= np.partition(found, cut)[cut]
        rows, found = rows[keep], found[keep]
    order = np.lexsort((rows, -found))[:CANDIDATES]
    hits = [Hit(int(rows[i]), float(found[i])) for i in order]
    for rank, hit in enumerate(namespace_first(hits, name, CANDIDATES), start=1):
        if hit.row in accepted:
            return rank
    return None


def measure(
    queries: Sequence[tuple[str, KnownAnswer]],
    *,
    lookup: Lookup,
    branches: Branches,
    embed: Callable[[str], Vectors],
) -> list[Measured]:
    """Rank every tuning query's first accepted answer at every level. Each query is a
    ``(file, query)`` pair."""
    rows = lookup.index.rows
    by_name: dict[str, list[int]] = {}
    for library in lookup.order.libraries:
        for low, high in lookup.spans(library.id):
            for row in range(low, high):
                by_name.setdefault(str(rows[row][4]), []).append(row)

    def name(row: int) -> str:
        return str(rows[row][4])

    measured = []
    for file, known in queries:
        if known.held_out:
            continue
        served = branches.labelled(LIBRARY, known.library)
        accepted = {
            row for answer in known.answers for row in by_name.get(answer, ()) if served[row]
        }
        scores = similarities(lookup, embed(known.query))
        levels = {}
        for level in LEVELS:
            labelled = branches.of(level, accepted) if accepted else None
            branch = served if labelled is None else labelled
            rank = branch_rank(scores, branch, accepted, name) if accepted else None
            levels[level] = Routed(rank, int(branch.sum()), labelled is None)
        measured.append(Measured(file, known, levels))
    return measured


def summary(results: Sequence[Measured], level: str) -> dict[str, Any]:
    """How many queries found an answer within each cutoff at ``level``, the mean
    reciprocal rank over the first :data:`MRR_DEPTH`, the median branch size, and how many
    queries fell back to their library."""
    routed = [result.levels[level] for result in results]
    count = len(routed)
    found = {
        f"found_in_{cutoff}": sum(1 for r in routed if r.rank is not None and r.rank <= cutoff)
        for cutoff in CUTOFFS
    }
    reciprocal = sum(1 / r.rank for r in routed if r.rank is not None and r.rank <= MRR_DEPTH)
    return {
        "queries": count,
        **found,
        "mean_reciprocal_rank": round(reciprocal / count, 4) if count else None,
        "median_rows": statistics.median(r.rows for r in routed) if count else None,
        "fallbacks": sum(1 for r in routed if r.fallback),
    }


def report_json(results: Sequence[Measured], index: DenseIndex) -> dict[str, Any]:
    """The whole diagnostic as a JSON document: totals per level, for each file and for all
    files, and every query's rank at every level."""
    files = dict.fromkeys(result.file for result in results)
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "oracle-routing",
        "split": "tuning",
        "candidates": CANDIDATES,
        "cutoffs": list(CUTOFFS),
        "levels": list(LEVELS),
        "index": index_json(index),
        "all": {level: summary(results, level) for level in LEVELS},
        "files": {
            file: {
                level: summary([r for r in results if r.file == file], level) for level in LEVELS
            }
            for file in files
        },
        "queries": [
            {
                "id": result.known.id,
                "file": result.file,
                "library": result.known.library,
                "levels": {
                    level: {"rank": routed.rank, "rows": routed.rows, "fallback": routed.fallback}
                    for level, routed in result.levels.items()
                },
            }
            for result in results
        ],
    }


def _table(name: str, totals: Mapping[str, Mapping[str, Any]], out: TextIO) -> None:
    count = totals[LEVELS[0]]["queries"]
    out.write(f"\n{name} ({count} tuning queries)\n")
    heads = "".join(f"{'top ' + str(cutoff):>9}" for cutoff in CUTOFFS)
    out.write(f"  {'level':10}{'rows':>9}{heads}{'MRR':>8}{'fallback':>10}\n")
    for level in LEVELS:
        row = totals[level]
        median = row["median_rows"]
        rows = "-" if median is None else f"{round(median):,}"
        found = "".join(f"{row[f'found_in_{cutoff}']:>9}" for cutoff in CUTOFFS)
        mrr = row["mean_reciprocal_rank"]
        out.write(
            f"  {level:10}{rows:>9}{found}{'-' if mrr is None else f'{mrr:.3f}':>8}"
            f"{row['fallbacks']:>10}\n"
        )


def render(report: Mapping[str, Any], out: TextIO) -> None:
    """A table of every level for all files, then one for each file."""
    index = report["index"]
    out.write(
        f"Index {clean(str(index['digest']))}, {int(index['count']):,} declarations, "
        f"model {clean(str(index['model']))}.\n"
        "Oracle routing, a diagnostic: the rank of the first accepted answer among the rows "
        "that share a label with it at each level, ranked as the lookup ranks a library "
        f"(best {report['candidates']} by similarity, then the namespace boost). Rows is the "
        "median branch size; a fallback query's answers have no label at that level, so it "
        "searched its library.\n"
    )
    _table("All files", report["all"], out)
    for file, totals in report["files"].items():
        _table(clean(file), totals, out)


def _api_maps(
    index: DenseIndex,
    sources: Sequence[Source],
    cache_dir: Path,
    protocols: tuple[str, ...],
    url_map: Mapping[str, str] | None,
) -> dict[str, frozenset[str]]:
    """Each indexed source's directories that hold an API map, at the index's commit, read
    from the Git objects ``physrag quality-sets`` keeps."""
    by_id = {source.id: source for source in sources}
    cache = RemoteCache(
        cache_dir / SNAPSHOT_CACHE, protocols=protocols, url_map=dict(url_map or {}), partial=False
    )
    found = {}
    for corpus in index.manifest["corpus"]:
        source, commit = by_id[str(corpus["source"])], str(corpus["commit"])
        repository = cache.repository(source.url)
        repository.fetch_commit(commit)
        found[source.id] = api_map_directories(list_api_maps(repository, commit))
    return found


def run_oracle(
    index_dir: Path,
    queries: Sequence[tuple[str, KnownAnswer]],
    *,
    order: LookupOrder,
    sources: Sequence[Source],
    threads: int | None,
    cache_dir: Path,
    as_json: bool,
    out: TextIO,
    err: TextIO,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Run the diagnostic on the index's live version and print the report.
    ``protocols`` and ``url_map`` are for tests."""
    try:
        index = DenseIndex(live_index(index_dir))
        lookup = Lookup(index, order, sources)
        api_maps = _api_maps(index, sources, cache_dir, protocols, url_map)
        branches = Branches(label_rows(index.rows, libraries_of_rows(lookup), api_maps))
        embedder = query_embedder(index, index_model(index), threads=threads, cache_dir=cache_dir)
        results = measure(
            queries,
            lookup=lookup,
            branches=branches,
            embed=lambda text: embedder.embed([text], query=True),
        )
    except (DenseIndexError, GitError, LookupFailed, ModelError, SetsFailed, StoreError) as error:
        err.write(f"error: {clean(str(error), 500)}\n")
        return 1
    report = report_json(results, index)
    if as_json:
        out.write(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        render(report, out)
    return 0
