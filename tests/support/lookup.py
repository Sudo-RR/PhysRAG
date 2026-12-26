"""A small lookup world for the tests of physrag mcp and physrag serve: two libraries over
two local sources, a tiny model, and an index of both."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag.dense import commands as dense_commands
from physrag.dense.embed import Embedder
from physrag.dense.index import build
from physrag.dense.models import MODELS, EmbeddingModel, RerankerModel
from physrag.dense.rerank import Reranker
from physrag.dense.store import IndexStore
from physrag.lookup.order import load_order
from physrag.lookup.service import LookupService
from physrag.registry.loader import load_registry
from support.benchmark import registry_document, source_entry
from support.dense import (
    EXAMPLE_URL,
    SECOND_URL,
    DenseSources,
    tiny_embedder,
    tiny_reranker,
    write_model_files,
)

ORDER = {
    "schema_version": 1,
    "libraries": [
        {"id": "example", "name": "Example", "roots": [{"source": "example", "module": "Example"}]},
        {"id": "second", "name": "Second", "roots": [{"source": "second", "module": "Second"}]},
    ],
    "mathematics_first": "second",
    "per_library": 2,
}
FIRST = "20261207T000000000001Z"
SECOND = "20261207T000000000002Z"


@dataclass
class World:
    root: Path
    corpus: DenseSources
    model: EmbeddingModel
    config: Path
    order: Path
    index: Path

    def build(self, path: Path, **options: Any) -> Path:
        max_tokens = options.pop("max_tokens", 64)
        embedder = tiny_embedder(self.model, max_tokens=max_tokens)
        build(embedder, self.corpus.sources, self.corpus.cache(), path, **options)
        return path


def make_world(root: Path) -> World:
    """Two libraries over two local sources, a tiny model, and an index of both."""
    corpus = DenseSources(root / "remotes")
    config = root / "sources.yaml"
    document = registry_document(
        source_entry("example", EXAMPLE_URL, "Example"),
        source_entry("second", SECOND_URL, "Second"),
    )
    config.write_text(yaml.safe_dump(document), encoding="utf-8")
    order = root / "lookup.yaml"
    order.write_text(yaml.safe_dump(ORDER), encoding="utf-8")
    model = write_model_files(root / "pinned")
    world = World(root, corpus, model, config, order, root / "index")
    world.build(world.index)
    return world


class Models:
    """The tiny model registered, the tiny reranker in place of the pinned one, and every
    load of either recorded."""

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        self.loaded: list[int] = []
        self.rerankers: list[tuple[str, Path, int | None]] = []
        self.reranker = tiny_reranker()
        monkeypatch.setitem(MODELS, world.model.id, world.model)

        def load_reranker(model: RerankerModel, models_dir: Path, threads: int | None) -> Reranker:
            self.rerankers.append((model.id, models_dir, threads))
            return self.reranker

        monkeypatch.setattr(dense_commands, "load_reranker", load_reranker)

        def load(
            model: EmbeddingModel, _: Path, max_tokens: int, batch_size: int, __: int | None
        ) -> Embedder:
            self.loaded.append(max_tokens)
            return tiny_embedder(model, max_tokens=max_tokens, batch_size=batch_size)

        monkeypatch.setattr(dense_commands, "load_embedder", load)


def live_store(world: World, root: Path) -> IndexStore:
    """A store at ``root`` whose live index is a copy of the world's."""
    store = IndexStore(root)
    store.root.mkdir()
    shutil.copytree(world.index, store.root / FIRST)
    store.publish(FIRST)
    return store


def service_for(
    world: World, index_dir: Path, *, rerank: bool = False, combined: bool = False
) -> LookupService:
    registry = load_registry(world.config)
    order = load_order(world.order, registry)
    return LookupService(
        index_dir,
        order,
        registry.sources,
        verify=True,
        threads=None,
        cache_dir=world.root / "cache",
        rerank=rerank,
        combined=combined,
    )
