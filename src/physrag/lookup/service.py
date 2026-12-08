"""A lookup that stays open between queries, for a long-running server.

The index is opened once, and the model once a query in words first needs it. Before each
query the store is asked which index is live, so an index that ``physrag dense update``
switched to is used from the next query on, and the old one is let go.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from physrag.dense.commands import index_model, query_embedder
from physrag.dense.embed import Embedder, Vectors
from physrag.dense.index import DenseIndex, DenseIndexError
from physrag.dense.models import ModelError
from physrag.dense.store import StoreError, live_index
from physrag.lookup.engine import Lookup, LookupFailed, answer_json, index_json
from physrag.lookup.order import LookupOrder
from physrag.registry.models import Source

UNAVAILABLE = (DenseIndexError, ModelError, LookupFailed, StoreError)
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
    ) -> None:
        """Open the index now, so a server with no usable index stops at once. Raises one
        of :data:`UNAVAILABLE`."""
        self.index_dir = index_dir
        self.order = order
        self.sources = sources
        self.verify = verify
        self.threads = threads
        self.cache_dir = cache_dir
        self._path: Path | None = None
        self._embedder: Embedder | None = None
        self._index, self._lookup = self._open()

    def _open(self) -> tuple[DenseIndex, Lookup]:
        path = live_index(self.index_dir)
        if path != self._path:
            index = DenseIndex(path, verify=self.verify)
            index_model(index)
            # Replacing the old index lets its memory maps go, so a later update can
            # delete its files, even on Windows.
            self._index, self._lookup = index, Lookup(index, self.order, self.sources)
            self._path = path
        return self._index, self._lookup

    def _embed(self, index: DenseIndex, query: str) -> Vectors:
        """Embed the query for ``index``, loading the model only if no loaded one fits."""
        model = index_model(index)
        max_tokens = int(index.manifest["parameters"]["max_tokens"])
        embedder = self._embedder
        if embedder is None or embedder.model != model or embedder.max_tokens != max_tokens:
            embedder = query_embedder(index, model, threads=self.threads, cache_dir=self.cache_dir)
            self._embedder = embedder
        return embedder.embed([query], query=True)

    def answer(self, text: str, *, mathematics: bool, per_library: int | None) -> dict[str, Any]:
        """The answer as ``physrag lookup --json`` gives it. Raises one of
        :data:`UNAVAILABLE`."""
        index, lookup = self._open()
        answer = lookup.find(
            text,
            mathematics=mathematics,
            per_library=per_library,
            embed=lambda query: self._embed(index, query),
        )
        return answer_json(answer, index)

    def status(self) -> dict[str, Any]:
        """The live index, as an answer describes it. Raises one of :data:`UNAVAILABLE`."""
        index, _ = self._open()
        return index_json(index)
