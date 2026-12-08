from __future__ import annotations

import datetime
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from physrag.dense.embed import Embedder
from physrag.dense.index import DenseIndex, DenseIndexError, build
from physrag.dense.store import LOCK, POINTER, IndexStore, StoreError
from physrag.dense.update import UpdateResult, update
from physrag.registry.models import Source
from support.dense import MECHANICS, DenseSources, strip_texts, tiny_embedder

START = datetime.datetime(2026, 12, 5, 19, 30, tzinfo=datetime.UTC)


class Clock:
    """A clock that moves on a minute each time it is read."""

    def __init__(self) -> None:
        self.moment = START

    def __call__(self) -> datetime.datetime:
        self.moment += datetime.timedelta(minutes=1)
        return self.moment


@pytest.fixture
def corpus(tmp_path: Path) -> DenseSources:
    return DenseSources(tmp_path / "remotes")


@pytest.fixture
def store(tmp_path: Path) -> IndexStore:
    return IndexStore(tmp_path / "store")


def run(
    corpus: DenseSources,
    store: IndexStore,
    *,
    embedder: Embedder | None = None,
    sources: Sequence[Source] | None = None,
    pins: Mapping[str, str] | None = None,
    keep: int = 2,
    check: Callable[[DenseIndex], None] | None = None,
    clock: Clock | None = None,
) -> UpdateResult:
    return update(
        store,
        embedder or tiny_embedder(),
        corpus.sources if sources is None else sources,
        corpus.cache(),
        pins=pins or {},
        keep=keep,
        check=check or (lambda _: None),
        now=clock or Clock(),
    )


def indexes(store: IndexStore) -> list[str]:
    return sorted(path.name for path in store.root.iterdir() if path.name not in {POINTER})


def manifest_of(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    return document


def move_on(corpus: DenseSources) -> str:
    """Change one declaration's doc comment and add a file with one more declaration."""
    return corpus.example.commit(
        {
            "Example/Mechanics.lean": MECHANICS.replace("A Lorentz boost.", "A boost along x."),
            "Example/Energy.lean": "/-- Rest energy. -/\ndef energy : Nat := 1\n",
        }
    )


def test_the_first_update_builds_the_live_index(corpus: DenseSources, store: IndexStore) -> None:
    checked: list[Path] = []
    result = run(corpus, store, check=lambda index: checked.append(index.path))
    assert result.status == "updated"
    assert (result.count, result.embedded, result.reused) == (5, 5, 0)
    assert result.before == {}
    assert result.commits == {"example": corpus.example.head(), "second": corpus.second.head()}
    assert result.index == store.root / "20261205T193100000000Z"
    assert store.current() == result.index
    assert checked == [result.index]
    assert result.pruned == ()
    assert indexes(store) == [result.index.name]
    assert result.to_json() == {
        "status": "updated",
        "index": result.index.name,
        "commits": result.commits,
        "before": {},
        "count": 5,
        "embedded": 5,
        "reused": 0,
        "pruned": [],
        "seconds": round(result.seconds, 3),
    }


def test_nothing_is_built_while_nothing_has_moved(corpus: DenseSources, store: IndexStore) -> None:
    first = run(corpus, store)
    checked: list[Path] = []
    again = run(corpus, store, check=lambda index: checked.append(index.path))
    assert again.status == "current"
    assert (again.index, again.count, again.embedded, again.reused) == (first.index, 5, 0, 0)
    assert again.before == again.commits == first.commits
    assert checked == []
    assert indexes(store) == [first.index.name]


def test_a_moved_ref_embeds_only_the_texts_that_changed(
    corpus: DenseSources, store: IndexStore, tmp_path: Path
) -> None:
    clock = Clock()
    first = run(corpus, store, clock=clock)
    moved = move_on(corpus)
    second = run(corpus, store, clock=clock)
    assert second.status == "updated"
    assert (second.count, second.embedded, second.reused) == (6, 2, 4)
    assert second.before == first.commits
    assert second.commits == {**first.commits, "example": moved}
    pointer = store.pointer()
    assert pointer is not None
    assert (pointer.current, pointer.previous) == (second.index.name, first.index.name)
    assert indexes(store) == [first.index.name, second.index.name]
    updated = manifest_of(second.index)
    assert updated["measurements"]["reused_from"] == manifest_of(first.index)["digest"]

    # An updated index is the index a clean build at the same commits makes.
    cache = corpus.cache("clean")
    clean = build(
        tiny_embedder(), corpus.sources, cache, tmp_path / "clean", commits=second.commits
    )
    assert updated["files"] == clean["files"]
    assert updated["digest"] == clean["digest"]
    assert np.array_equal(DenseIndex(second.index).vectors, DenseIndex(tmp_path / "clean").vectors)


def test_keeping_one_index_removes_the_previous(corpus: DenseSources, store: IndexStore) -> None:
    clock = Clock()
    first = run(corpus, store, clock=clock, keep=1)
    move_on(corpus)
    second = run(corpus, store, clock=clock, keep=1)
    assert second.pruned == (first.index.name,)
    assert indexes(store) == [second.index.name]
    with pytest.raises(StoreError, match="is gone"):
        store.roll_back()


def test_a_pin_holds_a_source_at_its_commit(corpus: DenseSources, store: IndexStore) -> None:
    clock = Clock()
    pinned = corpus.example.head()
    first = run(corpus, store, clock=clock)
    move_on(corpus)
    held = run(corpus, store, clock=clock, pins={"example": pinned})
    assert (held.status, held.index) == ("current", first.index)
    assert held.commits["example"] == pinned


def test_a_refused_index_never_goes_live(corpus: DenseSources, store: IndexStore) -> None:
    clock = Clock()
    first = run(corpus, store, clock=clock)
    move_on(corpus)

    def refuse(index: DenseIndex) -> None:
        raise DenseIndexError(f"{index.path.name} does not fit")

    with pytest.raises(DenseIndexError, match="does not fit"):
        run(corpus, store, clock=clock, check=refuse)
    assert store.current() == first.index
    assert indexes(store) == [first.index.name]


def test_an_interrupted_update_leaves_the_live_index(
    corpus: DenseSources, store: IndexStore
) -> None:
    clock = Clock()
    first = run(corpus, store, clock=clock)
    move_on(corpus)

    class Failing(Embedder):
        def embed(self, *_: Any, **__: Any) -> Any:
            raise KeyboardInterrupt

    plain = tiny_embedder()
    failing = Failing(plain.model, plain._tokenizer, plain._session, max_tokens=64, batch_size=2)
    with pytest.raises(KeyboardInterrupt):
        run(corpus, store, clock=clock, embedder=failing)
    assert store.current() == first.index
    assert indexes(store) == [first.index.name]
    assert not (store.root / LOCK).exists()
    # The next update starts afresh.
    assert run(corpus, store, clock=clock).embedded == 2


def test_another_token_limit_embeds_everything_again(
    corpus: DenseSources, store: IndexStore
) -> None:
    clock = Clock()
    first = run(corpus, store, clock=clock)
    result = run(corpus, store, clock=clock, embedder=tiny_embedder(max_tokens=32))
    assert (result.status, result.embedded, result.reused) == ("updated", 5, 0)
    assert result.index != first.index


def test_a_dropped_source_rebuilds_from_copies(corpus: DenseSources, store: IndexStore) -> None:
    clock = Clock()
    run(corpus, store, clock=clock)
    result = run(corpus, store, clock=clock, sources=corpus.sources[:1])
    assert (result.status, result.embedded, result.reused) == ("updated", 0, 5)
    assert result.commits == {"example": corpus.example.head()}


def test_an_excluded_module_rebuilds_without_its_files(
    corpus: DenseSources, store: IndexStore
) -> None:
    clock = Clock()
    run(corpus, store, clock=clock)
    example, second = corpus.sources
    narrowed = (replace(example, exclude=("Example.Twins",)), second)
    result = run(corpus, store, clock=clock, sources=narrowed)
    assert (result.status, result.count, result.embedded, result.reused) == ("updated", 3, 0, 3)
    assert "Example/Twins.lean" not in {row[1] for row in DenseIndex(result.index).rows}
    manifest = manifest_of(result.index)
    assert [entry["exclude"] for entry in manifest["corpus"]] == [["Example.Twins"], []]
    assert run(corpus, store, clock=clock, sources=narrowed).status == "current"
    # Taking the exclusion away brings the files back.
    assert run(corpus, store, clock=clock).count == 5


def test_an_index_from_before_exclusions_excluded_nothing(
    corpus: DenseSources, store: IndexStore
) -> None:
    first = run(corpus, store)
    path = first.index / "manifest.json"
    manifest = manifest_of(first.index)
    for entry in manifest["corpus"]:
        del entry["exclude"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert run(corpus, store).status == "current"


def test_an_index_from_an_older_extraction_is_rebuilt_from_copies(
    corpus: DenseSources, store: IndexStore
) -> None:
    clock = Clock()
    first = run(corpus, store, clock=clock)
    path = first.index / "manifest.json"
    manifest = manifest_of(first.index)
    del manifest["extraction"]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = run(corpus, store, clock=clock)
    assert (result.status, result.embedded, result.reused) == ("updated", 0, 5)
    assert manifest_of(result.index)["extraction"]["version"] == 2


def test_a_sampled_live_index_is_replaced_by_a_whole_one(
    corpus: DenseSources, store: IndexStore
) -> None:
    store.root.mkdir()
    name = "20261201T000000000000Z"
    build(tiny_embedder(), corpus.sources, corpus.cache(), store.root / name, sample=2)
    store.publish(name)
    result = run(corpus, store)
    assert result.status == "updated"
    assert (result.count, result.embedded, result.reused) == (5, 3, 2)


def test_a_live_index_without_texts_gains_them_from_copies(
    corpus: DenseSources, store: IndexStore
) -> None:
    first = run(corpus, store)
    strip_texts(first.index)
    result = run(corpus, store)
    assert result.status == "updated"
    assert (result.count, result.embedded, result.reused) == (5, 0, 5)
    assert DenseIndex(result.index, verify=True).has_texts
    assert run(corpus, store).status == "current"


def test_a_damaged_live_index_stops_the_update(corpus: DenseSources, store: IndexStore) -> None:
    first = run(corpus, store)
    vectors = np.load(first.index / "vectors.npy")
    vectors[0, 0] += 1
    np.save(first.index / "vectors.npy", vectors)
    with pytest.raises(DenseIndexError, match="files do not match the manifest's digests"):
        run(corpus, store)
    assert not (store.root / LOCK).exists()
    assert indexes(store) == [first.index.name]


def test_a_running_update_blocks_another(corpus: DenseSources, store: IndexStore) -> None:
    with store.locked(), pytest.raises(StoreError, match="another update is running"):
        run(corpus, store)
