"""A lookup over a dense index, its hits grouped by library (ADR 0005, decisions 1 and 2).

A query is answered in one of two ways:

- **exact name**: if the query is the full name of at least one declaration, the answer is
  those declarations, from every library that has them, and nothing else;
- **words**: otherwise, each library's best hits by the index's model, with a small boost
  for a declaration whose name is the namespace of other close hits
  (:func:`namespace_first`).

Groups come in the lookup order. Every library is searched whatever the others hold, so no
score cutoff is needed to decide that a library has "no" answer. A library with no rows in
the index says so. An answer never claims that a declaration does not exist: reading
source text misses some.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from physrag.benchmark.common import excluded, root_module
from physrag.dense.embed import Vectors
from physrag.dense.index import DenseIndex, Hit
from physrag.lookup.order import MAX_PER_LIBRARY, Library, LibraryRoot, LookupOrder
from physrag.registry.models import Source

SCHEMA_VERSION: Final = 1
MAX_QUERY_CHARS: Final = 1000
CANDIDATES: Final = 200
"""Rows, by similarity, from which each library's hits are chosen in a search in words."""
NAMESPACE_BOOST: Final = 0.01
"""What a candidate gains per unit of ln(1 + n), where n is the number of other candidates
inside its namespace. Chosen on the tuning queries of benchmarks/known-answers.yaml on
8 December 2026."""
NAMESPACE_PARTS: Final = 8
"""Namespaces deeper than this gain nothing, so counting stays linear in a name's length.
No name in Physlib or Mathlib had more than 7 parts on 8 December 2026."""

type Mode = Literal["exact", "words"]
type Span = tuple[int, int]


class LookupFailed(Exception):
    """The lookup cannot run as asked."""


class QueryInvalid(LookupFailed):
    """The query itself is at fault: empty, too long, or asking for too many hits."""


@dataclass(frozen=True, slots=True)
class Found:
    """One row of the index. ``score`` is the cosine similarity for a search in words, and
    None for an exact name."""

    row: int
    score: float | None


@dataclass(frozen=True, slots=True)
class Group:
    library: Library
    sources: tuple[str, ...]
    """The library's sources that the index holds rows from; empty if it holds none."""
    hits: tuple[Found, ...]


@dataclass(frozen=True, slots=True)
class Answer:
    query: str
    mode: Mode
    mathematics: bool
    per_library: int
    groups: tuple[Group, ...]


class Lookup:
    """An index with each row placed in its library."""

    def __init__(self, index: DenseIndex, order: LookupOrder, sources: Sequence[Source]) -> None:
        """Place every row of the index. Every source in the index must be in ``sources``,
        and every row must fall under a root of some library in ``order``. Rows from files the
        source's ``exclude`` list leaves out, in an index built before it did, are not served."""
        by_id = {source.id: source for source in sources}
        library_of = order.library_of()
        spans: dict[str, list[Span]] = {library.id: [] for library in order.libraries}
        names: dict[str, list[int]] = {}
        for source_id, (low, high) in index.ranges.items():
            source = by_id.get(source_id)
            if source is None:
                raise LookupFailed(f"the index holds source {source_id}, which the registry lacks")
            placed: dict[str, str] = {}
            current, start = "", low
            for row in range(low, high):
                path = index.rows[row][1]
                library_id = placed.get(path)
                if library_id is None and excluded(source, path):
                    library_id = placed[path] = ""
                if library_id is None:
                    module = root_module(source, path)
                    library = library_of.get(LibraryRoot(source_id, module or ""))
                    if library is None:
                        raise LookupFailed(
                            f"{path} in source {source_id} is under no library's roots; the "
                            "index and the lookup order disagree"
                        )
                    library_id = placed[path] = library.id
                if library_id != current:
                    if current:
                        spans[current].append((start, row))
                    current, start = library_id, row
                if library_id:
                    names.setdefault(index.rows[row][4], []).append(row)
            if current:
                spans[current].append((start, high))
        self.index = index
        self.order = order
        self._spans = spans
        self._names = names

    def _group(self, library: Library, hits: Sequence[Found]) -> Group:
        spans = self._spans[library.id]
        sources = dict.fromkeys(str(self.index.rows[low][0]) for low, _ in spans)
        return Group(library, tuple(sources), tuple(hits))

    def _holds(self, library: Library, row: int) -> bool:
        return any(low <= row < high for low, high in self._spans[library.id])

    def find(
        self,
        text: str,
        *,
        mathematics: bool,
        embed: Callable[[str], Vectors],
        per_library: int | None = None,
    ) -> Answer:
        """Answer the query. ``embed`` turns it into a query vector, and is called only for
        a search in words. ``per_library`` defaults to the order's."""
        query = text.strip()
        if not query:
            raise QueryInvalid("the query is empty")
        if len(query) > MAX_QUERY_CHARS:
            raise QueryInvalid(f"the query is longer than {MAX_QUERY_CHARS} characters")
        k = self.order.per_library if per_library is None else per_library
        if not 1 <= k <= MAX_PER_LIBRARY:
            raise QueryInvalid(f"hits per library must be between 1 and {MAX_PER_LIBRARY}")
        libraries = self.order.ordered(mathematics=mathematics)
        exact = self._names.get(query)
        if exact:
            groups = tuple(
                self._group(
                    library, [Found(row, None) for row in exact if self._holds(library, row)][:k]
                )
                for library in libraries
            )
            return Answer(query, "exact", mathematics, k, groups)
        vector = embed(query)
        groups = tuple(
            self._group(
                library,
                namespace_first(
                    self.index.search_spans(vector, CANDIDATES, self._spans[library.id])[0],
                    lambda row: str(self.index.rows[row][4]),
                    k,
                ),
            )
            for library in libraries
        )
        return Answer(query, "words", mathematics, k, groups)


def namespace_first(hits: Sequence[Hit], name: Callable[[int], str], k: int) -> list[Found]:
    """The best ``k`` of ``hits``, ranked by similarity plus :data:`NAMESPACE_BOOST` times
    ln(1 + n), where n is the number of other hits inside the hit's name as a namespace.

    A query about a concept finds the declarations about it, and the concept itself
    gains from them: ``LorentzGroup`` from ``LorentzGroup.boost``, ``LorentzGroup.detRep``
    and the rest. Each hit keeps its similarity as its score, so scores need not fall
    with rank."""
    inside: Counter[str] = Counter()
    for hit in hits:
        # The last part holds the rest of a deeper name, so every prefix counted is proper.
        parts = name(hit.row).split(".", NAMESPACE_PARTS)
        for end in range(1, len(parts)):
            inside[".".join(parts[:end])] += 1

    def boosted(hit: Hit) -> tuple[float, int]:
        return -(hit.score + NAMESPACE_BOOST * math.log1p(inside[name(hit.row)])), hit.row

    return [Found(hit.row, hit.score) for hit in sorted(hits, key=boosted)[:k]]


def index_json(index: DenseIndex) -> dict[str, Any]:
    """The index an answer comes from: its digest, model, row count and sample, if any."""
    manifest = index.manifest
    return {
        "digest": manifest["digest"],
        "model": manifest["model"]["id"],
        "count": manifest["count"],
        "sample": manifest["parameters"].get("sample"),
    }


def answer_json(answer: Answer, index: DenseIndex) -> dict[str, Any]:
    """The answer as a JSON document. Every hit names its library, source, commit, path
    and line."""
    manifest = index.manifest
    commits = {str(corpus["source"]): str(corpus["commit"]) for corpus in manifest["corpus"]}

    def hit(library: Library, rank: int, found: Found) -> dict[str, Any]:
        source, path, line, kind, name = index.rows[found.row]
        return {
            "rank": rank,
            "library": library.id,
            "source": source,
            "commit": commits[source],
            "path": path,
            "line": line,
            "kind": kind,
            "name": name,
            "score": None if found.score is None else round(found.score, 4),
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "lookup",
        "query": answer.query,
        "mode": answer.mode,
        "mathematics": answer.mathematics,
        "per_library": answer.per_library,
        "index": index_json(index),
        "groups": [
            {
                "library": group.library.id,
                "name": group.library.name,
                "indexed": bool(group.sources),
                "sources": [
                    {"source": source, "commit": commits[source]} for source in group.sources
                ],
                "hits": [
                    hit(group.library, rank, found)
                    for rank, found in enumerate(group.hits, start=1)
                ],
            }
            for group in answer.groups
        ],
    }
