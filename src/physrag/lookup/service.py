"""A lookup that stays open between queries, for a long-running server.

The index is opened once, and the models once a query in words first needs them. Before
each query the store is asked which index is live, so an index that ``physrag dense update``
switched to is used from the next query on, and the old one is let go.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from physrag.dense.commands import MODELS_CACHE, LazyReranker, index_model, query_embedder
from physrag.dense.embed import Embedder, Vectors
from physrag.dense.index import DenseIndex, DenseIndexError
from physrag.dense.models import ModelError
from physrag.dense.store import StoreError, live_index
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.engine import Lookup, LookupFailed, answer_json, index_json
from physrag.lookup.keyword import KeywordIndex, keyword_indexes
from physrag.lookup.order import LookupOrder
from physrag.lookup.overlay import Overlay, OverlayError, overlay_prior, overlay_summary
from physrag.lookup.ranker import RankerError, ranked_inputs
from physrag.registry.models import Source

if TYPE_CHECKING:
    from physrag.graph.rank import GraphRanking
    from physrag.graph.store import Graph


class GraphUnavailable(LookupFailed):
    """The graph does not fit the index."""


UNAVAILABLE = (DenseIndexError, ModelError, LookupFailed, StoreError, OverlayError, RankerError)
"""What :meth:`LookupService.answer` raises when it cannot answer."""


class LookupService:
    """Answer lookups from the index at ``index_dir``, or a store's live index."""

    def __init__(
        self,
        index_dir: Path,
        order: LookupOrder,
        sources: Sequence[Source],
        *,
        verify: bool,
        threads: int | None,
        cache_dir: Path,
        rerank: bool = False,
        combined: bool = False,
        overlay: Overlay | None = None,
        graph: Graph | None = None,
        ranked: Path | None = None,
    ) -> None:
        """Open the index now, so a server with no usable index stops at once. With
        ``rerank``, the pinned reranker reorders each library's best hits, and the index
        must hold its texts. ``combined`` does so too, after joining a keyword search of those
        texts and of Mathlib's descriptions, whose index is made in memory whenever an index is
        opened. With ``overlay``,
        its prior lifts the Mathlib that Physlib uses, and every index opened must hold
        Physlib at the overlay's revision. With ``graph``, the graph lifts what each query's
        best Mathlib hits are about, and every index opened must hold each source at the
        graph's revision. ``ranked``, a folder of trees, makes it a ranked lookup, which is
        combined too (:mod:`physrag.lookup.ranker`). Raises one of :data:`UNAVAILABLE`."""
        combined = combined or ranked is not None
        self.ranked = ranked
        self.index_dir = index_dir
        self.order = order
        self.sources = sources
        self.verify = verify
        self.threads = threads
        self.cache_dir = cache_dir
        self.reranker = (
            LazyReranker(threads=threads, cache_dir=cache_dir) if rerank or combined else None
        )
        self.combined = combined
        self.overlay = overlay
        self.graph = graph
        self._prior: dict[int, float] | None = None
        self._expand: GraphRanking | None = None
        self._keyword: Mapping[str, KeywordIndex] | None = None
        self._descriptions: Mapping[int, str] = {}
        self._ranked: dict[str, Any] = {}
        self._path: Path | None = None
        self._embedder: Embedder | None = None
        self._index, self._lookup = self._open()

    def _open(self) -> tuple[DenseIndex, Lookup]:
        path = live_index(self.index_dir)
        if path != self._path:
            index = DenseIndex(path, verify=self.verify)
            index_model(index)
            if self.reranker is not None and not index.has_texts:
                raise LookupFailed(
                    f"{path.as_posix()} holds no texts to re-rank; update or build it again "
                    "with this version"
                )
            lookup = Lookup(index, self.order, self.sources)
            prior = None if self.overlay is None else overlay_prior(self.overlay, lookup)
            expand = None if self.graph is None else self._ranking(self.graph, index, lookup)
            descriptions: Mapping[int, str] = {}
            keyword = None
            if self.combined:
                descriptions = load_descriptions(lookup, self.cache_dir / MODELS_CACHE)
                keyword = keyword_indexes(lookup, descriptions)
            # Replacing the old index lets its memory maps go, so a later update can
            # delete its files, even on Windows.
            self._index, self._lookup, self._prior = index, lookup, prior
            self._expand, self._keyword = expand, keyword
            self._descriptions = descriptions
            self._ranked = (
                {}
                if self.ranked is None
                else ranked_inputs(index, self.ranked, self.cache_dir, self.threads)
            )
            self._path = path
        return self._index, self._lookup

    def _ranking(self, graph: Graph, index: DenseIndex, lookup: Lookup) -> GraphRanking:
        from physrag.graph.rank import GraphRanking
        from physrag.graph.store import GraphError

        spans = {library.id: lookup.spans(library.id) for library in self.order.libraries}
        try:
            return GraphRanking(graph, index, spans)
        except GraphError as error:
            raise GraphUnavailable(str(error)) from None

    def _embed(self, index: DenseIndex, query: str) -> Vectors:
        """Embed the query for ``index``, loading the model only if no loaded one fits."""
        model = index_model(index)
        max_tokens = int(index.manifest["parameters"]["max_tokens"])
        embedder = self._embedder
        if embedder is None or embedder.model != model or embedder.max_tokens != max_tokens:
            embedder = query_embedder(index, model, threads=self.threads, cache_dir=self.cache_dir)
            self._embedder = embedder
        return embedder.embed([query], query=True)

    def live_index(self) -> DenseIndex:
        """The live index, opened again if the store has moved on."""
        return self._open()[0]

    def answer(self, text: str, *, mathematics: bool, per_library: int | None) -> dict[str, Any]:
        """The answer as ``physrag lookup --json`` gives it. Raises one of
        :data:`UNAVAILABLE`."""
        index, lookup = self._open()
        answer = lookup.find(
            text,
            mathematics=mathematics,
            per_library=per_library,
            embed=lambda query: self._embed(index, query),
            rerank=self.reranker,
            prior=self._prior,
            expand=self._expand,
            keyword=self._keyword,
            descriptions=self._descriptions,
            **self._ranked,
        )
        return answer_json(answer, index)

    def status(self) -> dict[str, Any]:
        """The live index, as an answer describes it. Raises one of :data:`UNAVAILABLE`."""
        index, _ = self._open()
        return index_json(index)

    def overlay_status(self) -> dict[str, Any] | None:
        """The overlay the answers are ranked with, as a quality report records it."""
        return None if self.overlay is None else overlay_summary(self.overlay)

    def graph_status(self) -> dict[str, Any] | None:
        """The graph ranking the answers use, as a quality report records it."""
        self._open()
        return None if self._expand is None else self._expand.status()
