"""A lookup over a dense index, its hits grouped by library (ADR 0005, decisions 1 and 2).

A query is answered in one of two ways:

- **exact name**: if the query is the full name of at least one declaration, the answer is
  those declarations, from every library that has them, and nothing else;
- **words**: otherwise, each library's best hits by the index's model, with a small boost
  for a declaration whose name is the namespace of other close hits
  (:func:`namespace_first`). If a reranker is given, it then reorders each library's best
  :data:`RERANK_DEPTH` hits (:func:`reranked`). If keyword indexes are given too, each
  library's best hits by keyword join its best by meaning first, and the reranker reorders
  the best :data:`COMBINED_RERANK_DEPTH`. If a ranker is given too, each library's candidates
  are those of every search, and the ranker chooses and orders them
  (:mod:`physrag.lookup.ranker`).

Groups come in the lookup order. Every library is searched whatever the others hold, so no
score cutoff is needed to decide that a library has "no" answer. A library with no rows in
the index says so. An answer never claims that a declaration does not exist: reading
source text misses some.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol

import numpy as np

from physrag.benchmark.common import clean, excluded, root_module
from physrag.dense.embed import Vectors
from physrag.dense.index import DenseIndex, Hit
from physrag.dense.records import MAX_STATEMENT_CHARS, statement_of
from physrag.lookup.keyword import DEPTH, KeywordIndex, described, fuse
from physrag.lookup.order import MAX_PER_LIBRARY, Library, LibraryRoot, LookupOrder
from physrag.lookup.ranker import (
    CHOSEN,
    EACH,
    KEYWORD_SCORED,
    Candidate,
    Ranker,
    Searches,
    second_signals,
    signals,
)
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
RERANK_DEPTH: Final = 10
"""How many of each library's best hits, after the namespace boost, a reranker reorders.
Chosen over 5 on the known-answer queries on 8 December 2026: it found more answers first
and in the top 5."""
COMBINED_RERANK_DEPTH: Final = 30
"""How many of each library's best hits a reranker reorders in a combined search. On
LeanExplore Bench's development queries 20 scored 64.7, 30 scored 66.0 and 50 scored 65.9
(27 December 2026, docs/lookup.md)."""

type Mode = Literal["exact", "words"]
type Span = tuple[int, int]


class _Named(Protocol):
    @property
    def id(self) -> str: ...


class Rerank(Protocol):
    """A model that scores how relevant each text is to a query: the higher, the more."""

    @property
    def model(self) -> _Named: ...

    def scores(self, query: str, texts: Sequence[str]) -> Sequence[float]: ...


class _Lift(Protocol):
    @property
    def extra(self) -> Sequence[Hit]: ...

    @property
    def lifts(self) -> Mapping[int, float]: ...


class Expand(Protocol):
    """Adds candidates to a library's ranking and lifts some of its rows, from what its first
    rows are: ``physrag.graph.rank.GraphRanking``."""

    @property
    def seeds(self) -> int: ...

    def lift(
        self, library: str, first: Sequence[int], candidates: Sequence[Hit], vector: Vectors
    ) -> _Lift: ...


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
    reranker: str | None = None
    """The model that reordered each library's best hits, if one did."""


class Lookup:
    """An index with each row placed in its library."""

    def __init__(self, index: DenseIndex, order: LookupOrder, sources: Sequence[Source]) -> None:
        """Place every row of the index. Every source in the index must be in ``sources``,
        and every row must fall under a root of some library in ``order``. Rows from files the
        source's ``exclude`` list leaves out, in an index built before it did, are not served."""
        by_id = {source.id: source for source in sources}
        library_of = order.library_of()
        off = order.switched_off()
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
                    root = LibraryRoot(source_id, root_module(source, path) or "")
                    library = library_of.get(root)
                    if root in off:
                        library_id = placed[path] = ""
                    elif library is None:
                        raise LookupFailed(
                            f"{path} in source {source_id} is under no library's roots; the "
                            "index and the lookup order disagree"
                        )
                    else:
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

    def exact(self, query: str) -> bool:
        """Whether the query is the full name of a declaration, so a lookup answers it at once."""
        return query in self._names

    def spans(self, library: str) -> tuple[Span, ...]:
        """The ranges of rows that the library with this ID serves, in order."""
        return tuple(self._spans[library])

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
        rerank: Rerank | None = None,
        prior: Mapping[int, float] | None = None,
        expand: Expand | None = None,
        keyword: Mapping[str, KeywordIndex] | None = None,
        descriptions: Mapping[int, str] | None = None,
        ranker: Ranker | None = None,
        large: Callable[[str], Vectors] | None = None,
        uses: Any = None,
    ) -> Answer:
        """Answer the query. ``embed`` turns it into a query vector, and is called only for
        a search in words, as is ``rerank``. ``per_library`` defaults to the order's.
        ``prior`` adds to the ranking score of the rows it names, as :func:`namespace_first`
        says; an exact name is answered without it. ``expand`` may add candidates and lifts
        to each library's ranking, from the library's first rows in this order. ``keyword``,
        an index for each library, joins a search by keyword to the search by meaning.
        ``descriptions``, by row, are read by the reranker before the row's text. ``ranker``,
        with ``rerank`` and ``keyword``, chooses and orders each library's candidates from
        every search: ``large`` embeds the query for the larger model's vectors, if the index
        holds them, and ``uses`` gives each row's use signals
        (:func:`physrag.dense.uses.log_uses`)."""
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
        if rerank is not None and not self.index.has_texts:
            raise LookupFailed(
                f"{self.index.path.as_posix()} holds no texts to re-rank; update or build it "
                "again with this version"
            )
        vector = embed(query)
        if ranker is not None:
            if rerank is None or keyword is None:
                raise LookupFailed("the ranker needs the reranker and the keyword search")
            wide = None if large is None or self.index.large is None else large(query)
            groups = tuple(
                self._group(
                    library,
                    self.ranked(
                        query,
                        library,
                        vector,
                        wide,
                        keyword[library.id],
                        ranker,
                        rerank,
                        descriptions or {},
                        uses,
                        prior,
                    )[:k],
                )
                for library in libraries
            )
            return Answer(query, "words", mathematics, k, groups, rerank.model.id)
        rerank_depth = RERANK_DEPTH if keyword is None else COMBINED_RERANK_DEPTH
        depth = k if rerank is None else max(k, rerank_depth)
        if keyword is not None:
            depth = DEPTH

        def name(row: int) -> str:
            return str(self.index.rows[row][4])

        def best(library: Library) -> list[Found]:
            candidates: Sequence[Hit] = self.index.search_spans(
                vector, CANDIDATES, self._spans[library.id]
            )[0]
            lifts = prior
            if expand is not None:
                first = [
                    found.row for found in namespace_first(candidates, name, expand.seeds, prior)
                ]
                lift = expand.lift(library.id, first, candidates, vector)
                if lift.extra:
                    candidates = [*candidates, *lift.extra]
                if lift.lifts:
                    merged = dict(prior or {})
                    for row, value in lift.lifts.items():
                        merged[row] = merged.get(row, 0.0) + value
                    lifts = merged
            hits = namespace_first(candidates, name, depth, lifts)
            if keyword is not None:
                scores = {hit.row: hit.score for hit in hits}
                hits = [
                    Found(row, scores.get(row, float(self.index.vectors[row] @ vector[0])))
                    for row in fuse([hit.row for hit in hits], keyword[library.id].best(query))
                ]
            if rerank is not None:
                head = hits[:rerank_depth]
                texts = [
                    described(found.row, self.index.text(found.row), descriptions or {})
                    for found in head
                ]
                hits = reranked(head, rerank.scores(query, texts)) + hits[rerank_depth:]
            return hits[:k]

        groups = tuple(self._group(library, best(library)) for library in libraries)
        reranker = None if rerank is None else rerank.model.id
        return Answer(query, "words", mathematics, k, groups, reranker)

    def searches(
        self,
        query: str,
        library: Library,
        vector: Vectors,
        wide: Vectors | None,
        keyword: KeywordIndex,
        prior: Mapping[int, float] | None = None,
    ) -> Searches:
        """Each search's ranking of the library's rows, for the ranker."""
        spans = self._spans[library.id]
        near = self.index.search_spans(vector, CANDIDATES, spans)[0]
        meaning = [
            found.row
            for found in namespace_first(near, lambda r: str(self.index.rows[r][4]), EACH, prior)
        ]
        words = keyword.scored(query, KEYWORD_SCORED)
        fused = fuse(meaning[:DEPTH], [row for row, _ in words[:DEPTH]])
        large: list[tuple[int, float]] = []
        if wide is not None:
            large = [(hit.row, hit.score) for hit in self.index.search_large(wide, EACH, spans)]
        found = Searches(meaning, words, large, fused, {}, {})
        pool = found.pool()
        cosine = dict(zip(pool, (self.index.vectors[pool] @ vector[0]).tolist(), strict=True))
        wide_cosine: dict[int, float] = {}
        if wide is not None and self.index.large is not None:
            scores = np.asarray(self.index.large[pool], dtype=np.float32) @ wide[0]
            wide_cosine = dict(zip(pool, scores.tolist(), strict=True))
        return Searches(meaning, words, large, fused, cosine, wide_cosine)

    def candidates(
        self, rows: Sequence[int], descriptions: Mapping[int, str], uses: Any
    ) -> list[Candidate]:
        """What the ranker reads of each row."""
        return [
            Candidate(
                row,
                str(self.index.rows[row][4]),
                str(self.index.rows[row][3]),
                self.index.text(row),
                descriptions.get(row),
                (0.0, 0.0) if uses is None else (float(uses[row, 0]), float(uses[row, 1])),
            )
            for row in rows
        ]

    def ranked(
        self,
        query: str,
        library: Library,
        vector: Vectors,
        wide: Vectors | None,
        keyword: KeywordIndex,
        ranker: Ranker,
        rerank: Rerank,
        descriptions: Mapping[int, str],
        uses: Any,
        prior: Mapping[int, float] | None = None,
    ) -> list[Found]:
        """The library's candidates in the ranker's order: the :data:`CHOSEN` the first trees
        put first, reordered by the second trees with the reranker's scores, then the rest."""
        found = self.searches(query, library, vector, wide, keyword, prior)
        pool = found.pool()
        if not pool:
            return []
        candidates = self.candidates(pool, descriptions, uses)
        first = signals(query, found, candidates)
        scores = ranker.first(first)
        order = np.argsort(-scores, kind="stable")
        chosen = order[:CHOSEN]
        texts = [described(pool[i], candidates[i].text, descriptions) for i in chosen]
        read = rerank.scores(query, texts)
        if len(read) != len(chosen) or not all(map(math.isfinite, read)):
            raise LookupFailed("the reranker did not give one finite score per hit")
        second = second_signals({k: v[chosen] for k, v in first.items()}, scores[chosen], read)
        final = chosen[np.argsort(-ranker.last(second), kind="stable")]
        rows = [pool[i] for i in [*final, *order[CHOSEN:]]]
        return [Found(row, found.cosine[row]) for row in rows]


def namespace_first(
    hits: Sequence[Hit],
    name: Callable[[int], str],
    k: int,
    prior: Mapping[int, float] | None = None,
) -> list[Found]:
    """The best ``k`` of ``hits``, ranked by similarity plus :data:`NAMESPACE_BOOST` times
    ln(1 + n), where n is the number of other hits inside the hit's name as a namespace,
    plus the hit's row's ``prior``, if any.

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

    lifts = prior or {}

    def boosted(hit: Hit) -> tuple[float, int]:
        boost = NAMESPACE_BOOST * math.log1p(inside[name(hit.row)])
        return -(hit.score + boost + lifts.get(hit.row, 0.0)), hit.row

    return [Found(hit.row, hit.score) for hit in sorted(hits, key=boosted)[:k]]


def reranked(hits: Sequence[Found], scores: Sequence[float]) -> list[Found]:
    """The hits in the order of their reranker scores, one score per hit, best first; ties
    keep their order. Each hit keeps its similarity as its score."""
    if len(scores) != len(hits) or not all(map(math.isfinite, scores)):
        raise LookupFailed("the reranker did not give one finite score per hit")
    order = sorted(range(len(hits)), key=lambda index: -scores[index])
    return [hits[index] for index in order]


def index_json(index: DenseIndex) -> dict[str, Any]:
    """The index an answer comes from: its digest, model, row count and sample, if any."""
    manifest = index.manifest
    return {
        "digest": manifest["digest"],
        "model": manifest["model"]["id"],
        "count": manifest["count"],
        "sample": manifest["parameters"].get("sample"),
    }


def statement(index: DenseIndex, row: int) -> str | None:
    """The declaration's statement as its source writes it, or None from an index without
    texts or from before extraction 3, whose statements can be cut short or hold comments."""
    if not index.has_texts or index.manifest.get("extraction", {}).get("version", 1) < 3:
        return None
    return clean(statement_of(index.text(row)), MAX_STATEMENT_CHARS + 2)


def additive_of(index: DenseIndex, row: int) -> str | None:
    """The declaration that ``to_additive`` makes this one from, if it does: the statement is
    then PhysRAG's translation. An index keeps both at the original's line, the original first."""
    file, line = index.rows[row][:2], index.rows[row][2]
    original = None
    for before in range(row - 1, -1, -1):
        if index.rows[before][:2] != file:
            break
        if index.rows[before][2] == line:
            original = str(index.rows[before][4])
    return original


def answer_json(answer: Answer, index: DenseIndex) -> dict[str, Any]:
    """The answer as a JSON document. Every hit names its library, source, commit, path
    and line, and gives its statement if the index holds whole ones."""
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
            "statement": statement(index, found.row),
            "additive_of": additive_of(index, found.row),
            "score": None if found.score is None else round(found.score, 4),
        }

    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "lookup",
        "query": answer.query,
        "mode": answer.mode,
        "mathematics": answer.mathematics,
        "per_library": answer.per_library,
        "reranker": answer.reranker,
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
