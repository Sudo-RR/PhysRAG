from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from physrag.dense import index as dense_index
from physrag.dense.embed import Embedder
from physrag.dense.index import (
    DenseIndex,
    DenseIndexError,
    Hit,
    Large,
    build,
    reusable,
    text_digests,
)
from physrag.dense.records import Record, records
from support.dense import DIMENSIONS, DenseSources, strip_texts, tiny_embedder


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> DenseSources:
    return DenseSources(tmp_path_factory.mktemp("dense"))


@pytest.fixture(scope="module")
def built(corpus: DenseSources) -> tuple[Path, dict[str, Any]]:
    path = corpus.root / "index"
    return path, build(tiny_embedder(), corpus.sources, corpus.cache(), path)


def names(index: DenseIndex, hits: list[Hit]) -> list[str]:
    return [str(index.rows[hit.row][4]) for hit in hits]


def test_the_manifest_records_model_sources_and_files(
    corpus: DenseSources, built: tuple[Path, dict[str, Any]]
) -> None:
    path, manifest = built
    assert sorted(item.name for item in path.iterdir()) == [
        "manifest.json",
        "records.json",
        "text-digests.npy",
        "text-offsets.npy",
        "texts.bin",
        "uses.npy",
        "vectors.npy",
    ]
    assert json.loads((path / "manifest.json").read_text(encoding="utf-8")) == manifest
    assert manifest["kind"] == "dense-index"
    assert manifest["model"] == tiny_embedder().model.fingerprint()
    assert manifest["representation"] == {"id": "declaration-text", "version": 1}
    assert manifest["extraction"] == {"id": "lean-source-text", "version": 3}
    assert manifest["parameters"] == {
        "max_tokens": 64,
        "max_file_bytes": 4 * 1024 * 1024,
        "sample": None,
    }
    assert manifest["count"] == 5
    example, second = manifest["corpus"]
    assert example["commit"] == corpus.example.head()
    assert (example["rows"], example["files"], example["declarations"]) == ([0, 5], 3, 5)
    assert (example["additive"], example["exclude"]) == (0, [])
    assert example["skipped"] == [{"path": "Example/Latin1.lean", "reason": "not valid UTF-8"}]
    assert (second["rows"], second["files"], second["skipped"]) == ([5, 5], 1, [])
    assert second["declarations"] == 0
    names = (
        "vectors.npy",
        "text-digests.npy",
        "texts.bin",
        "text-offsets.npy",
        "records.json",
        "uses.npy",
    )
    assert sorted(manifest["files"]) == sorted(names)
    for name in names:
        expected = "sha256:" + hashlib.sha256((path / name).read_bytes()).hexdigest()
        assert manifest["files"][name] == expected
    assert manifest["digest"].startswith("sha256:")
    taken = manifest["measurements"]
    assert taken["bytes"]["vectors.npy"] == (path / "vectors.npy").stat().st_size
    assert {"read_seconds", "embed_seconds", "per_second", "batch_size", "cpus"} <= set(taken)
    assert (taken["embedded"], taken["reused"], taken["reused_from"]) == (5, 0, None)
    index = DenseIndex(path, verify=True)
    texts = [record.text() for record in example_records(corpus)]
    assert np.array_equal(index.digests, text_digests(texts))
    assert index.digests[0].tobytes() == hashlib.sha256(texts[0].encode()).digest()


def test_search_ranks_by_similarity(built: tuple[Path, dict[str, Any]]) -> None:
    index = DenseIndex(built[0], verify=True)
    embedder = tiny_embedder()
    queries = embedder.embed(["Poisson bracket", "Hilbert space inner product"], query=True)
    first, second = index.search(queries, 2)
    assert names(index, first)[0] == "Mechanics.poissonBracket"
    assert names(index, second)[0] == "Mechanics.inner"
    assert first[0].score > first[1].score
    assert index.vectors.shape == (5, DIMENSIONS)


def test_ties_go_to_the_lower_row_whatever_the_blocks(
    built: tuple[Path, dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = edited(built, tmp_path)
    # One-hot rows score exactly 0 or 1 against a one-hot query, so ties are exact.
    unit = np.eye(DIMENSIONS, dtype=np.float32)
    np.save(path / "vectors.npy", unit[[1, 0, 2, 0, 3]])
    index = DenseIndex(path)
    query = unit[:1]
    expected = [Hit(1, 1.0), Hit(3, 1.0), Hit(0, 0.0), Hit(2, 0.0), Hit(4, 0.0)]
    for rows in (1, 2, 3, 65_536):
        monkeypatch.setattr(dense_index, "BLOCK_ROWS", rows)
        for k in range(1, 7):
            assert index.search(query, k)[0] == expected[:k]


def test_queries_can_be_limited_to_sources(built: tuple[Path, dict[str, Any]]) -> None:
    index = DenseIndex(built[0])
    queries = tiny_embedder().embed(["Poisson bracket"] * 4, query=True)
    found = index.search(queries, 3, sources=[None, {"second"}, ["example"], {"absent"}])
    assert len(found[0]) == 3
    assert found[1] == []
    assert found[2] == found[0]
    assert found[3] == []


def test_queries_can_be_limited_to_row_spans(built: tuple[Path, dict[str, Any]]) -> None:
    index = DenseIndex(built[0])
    query = tiny_embedder().embed(["Poisson bracket"], query=True)
    everything = index.search(query, 5)[0]
    assert index.search_spans(query, 5, [(0, 5)]) == [everything]
    # Spans, in any order, are searched as one set of rows.
    found = index.search_spans(query, 5, [(3, 5), (0, 1)])[0]
    assert [hit.row for hit in found] == [hit.row for hit in everything if hit.row in {0, 3, 4}]
    assert index.search_spans(query, 5, [(2, 2)]) == [[]]
    assert index.search_spans(query, 5, []) == [[]]


SPANS_REFUSED = "spans must lie within the index and not overlap"


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda index, q: index.search(q, 0), "k must be between 1 and 1000"),
        (lambda index, q: index.search(q, 1001), "k must be between 1 and 1000"),
        (lambda index, q: index.search(q[:, :3], 1), "queries must have shape"),
        (lambda index, q: index.search(q[0], 1), "queries must have shape"),
        (lambda index, q: index.search(q, 1, sources=[]), "one source limit per query"),
        (lambda index, q: index.search_spans(q, 0, [(0, 1)]), "k must be between 1 and 1000"),
        (lambda index, q: index.search_spans(q[0], 1, [(0, 1)]), "queries must have shape"),
        (lambda index, q: index.search_spans(q, 1, [(0, 6)]), SPANS_REFUSED),
        (lambda index, q: index.search_spans(q, 1, [(-1, 2)]), SPANS_REFUSED),
        (lambda index, q: index.search_spans(q, 1, [(3, 2)]), SPANS_REFUSED),
        (lambda index, q: index.search_spans(q, 1, [(2, 4), (0, 3)]), SPANS_REFUSED),
    ],
)
def test_bad_searches_are_refused(
    built: tuple[Path, dict[str, Any]],
    call: Callable[[DenseIndex, np.ndarray[Any, Any]], object],
    message: str,
) -> None:
    index = DenseIndex(built[0])
    with pytest.raises(DenseIndexError, match=message):
        call(index, tiny_embedder().embed(["space"], query=True))


def test_a_sample_is_seeded_and_kept_in_order(
    corpus: DenseSources, built: tuple[Path, dict[str, Any]], tmp_path: Path
) -> None:
    full = DenseIndex(built[0])
    first = build(tiny_embedder(), corpus.sources, corpus.cache(), tmp_path / "a", sample=2)
    again = build(tiny_embedder(), corpus.sources, corpus.cache(), tmp_path / "b", sample=2)
    assert first["parameters"]["sample"] == {"per_source": 2, "seed": dense_index.SAMPLE_SEED}
    assert first["count"] == 2
    example, second = first["corpus"]
    assert (example["rows"], example["declarations"]) == ([0, 2], 5)
    assert (second["rows"], second["declarations"]) == ([2, 2], 0)
    # The same seed picks the same declarations, so the files match byte for byte.
    assert again["files"] == first["files"]
    sampled = DenseIndex(tmp_path / "a", verify=True)
    # The sample is a subset of the full index, in the full index's order.
    positions = [full.rows.index(row) for row in sampled.rows]
    assert positions == sorted(positions)
    assert np.array_equal(sampled.vectors, full.vectors[positions])
    # A sample at least as large as the source keeps everything.
    whole = build(tiny_embedder(), corpus.sources, corpus.cache(), tmp_path / "c", sample=5)
    assert DenseIndex(tmp_path / "c").rows == full.rows
    assert whole["parameters"]["sample"] == {"per_source": 5, "seed": dense_index.SAMPLE_SEED}


def test_builds_that_cannot_proceed_are_refused(corpus: DenseSources, tmp_path: Path) -> None:
    sources = corpus.sources
    cache = corpus.cache()
    (tmp_path / "exists").mkdir()
    with pytest.raises(DenseIndexError, match="already exists"):
        build(tiny_embedder(), sources, cache, tmp_path / "exists")
    with pytest.raises(DenseIndexError, match="sample must be at least 1"):
        build(tiny_embedder(), sources, cache, tmp_path / "c", sample=0)
    with pytest.raises(DenseIndexError, match="pins name sources that are not indexed"):
        build(tiny_embedder(), sources[:1], cache, tmp_path / "a", commits={"second": "0" * 40})
    with pytest.raises(DenseIndexError, match="bytes of Lean files under the roots"):
        build(tiny_embedder(), sources, cache, tmp_path / "b", max_source_bytes=10)
    assert sorted(item.name for item in tmp_path.iterdir()) == ["exists"]


def test_a_failed_build_leaves_nothing_behind(corpus: DenseSources, tmp_path: Path) -> None:
    class Failing(Embedder):
        def embed(self, *_: Any, **__: Any) -> Any:
            raise RuntimeError("the model failed")

    embedder = tiny_embedder()
    failing = Failing(
        embedder.model, embedder._tokenizer, embedder._session, max_tokens=8, batch_size=1
    )
    (tmp_path / "index.partial").mkdir()
    (tmp_path / "index.partial" / "stale").write_bytes(b"left by an earlier run")
    with pytest.raises(RuntimeError, match="the model failed"):
        build(failing, corpus.sources, corpus.cache(), tmp_path / "index")
    assert list(tmp_path.iterdir()) == []


def test_an_index_without_declarations_builds_and_searches(
    corpus: DenseSources, tmp_path: Path
) -> None:
    manifest = build(tiny_embedder(), corpus.sources[1:], corpus.cache(), tmp_path / "empty")
    assert (manifest["count"], manifest["measurements"]["per_second"]) == (0, None)
    index = DenseIndex(tmp_path / "empty", verify=True)
    assert index.search(tiny_embedder().embed(["space"], query=True), 3) == [[]]
    assert index.has_texts
    assert (tmp_path / "empty" / "texts.bin").stat().st_size == 0


def edited(built: tuple[Path, dict[str, Any]], tmp_path: Path) -> Path:
    copy = tmp_path / "copy"
    shutil.copytree(built[0], copy)
    return copy


def rewrite(path: Path, change: Callable[[dict[str, Any]], object]) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda p: (p / "manifest.json").unlink(), "cannot be read"),
        (lambda p: (p / "vectors.npy").unlink(), "is not a readable index"),
        (lambda p: (p / "text-digests.npy").unlink(), "is not a readable index"),
        (
            lambda p: np.save(p / "text-digests.npy", np.zeros((5, 31), np.uint8)),
            "text digests are uint8",
        ),
        (
            lambda p: np.save(p / "text-digests.npy", np.zeros((5, 32), np.int8)),
            "text digests are int8",
        ),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d["files"].pop("text-digests.npy")),
            "'text-digests.npy'",
        ),
        (lambda p: (p / "manifest.json").write_text("[]"), "expected a JSON object"),
        (lambda p: (p / "records.json").write_text("[]"), "expected JSON objects"),
        (lambda p: (p / "manifest.json").write_text('{"a": 1, "a": 2}'), "duplicate key"),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d.update(kind="other")),
            "not a version 2 dense index",
        ),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d.update(count=4)),
            "vectors are float32",
        ),
        (
            lambda p: rewrite(p / "records.json", lambda d: d["rows"].pop()),
            "the records do not hold 5 rows",
        ),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d["corpus"][1].update(rows=[4, 5])),
            "source rows overlap or leave gaps",
        ),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d["corpus"].pop(0)),
            "source rows overlap or leave gaps",
        ),
        (
            lambda p: rewrite(
                p / "manifest.json",
                lambda d: (d["corpus"][0].update(rows=[0, 4]), d["corpus"][1].update(rows=[4, 4])),
            ),
            "source rows cover 4 of 5",
        ),
        (
            lambda p: rewrite(
                p / "manifest.json", lambda d: d["corpus"][1].update(source="example")
            ),
            "source rows overlap or leave gaps",
        ),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d["corpus"][1].update(rows=[5, 4])),
            "source rows overlap or leave gaps",
        ),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d.pop("model")),
            "'model'",
        ),
        (lambda p: (p / "texts.bin").unlink(), "is not a readable index"),
        (lambda p: (p / "text-offsets.npy").unlink(), "is not a readable index"),
        (
            lambda p: rewrite(p / "manifest.json", lambda d: d["files"].pop("text-offsets.npy")),
            "'text-offsets.npy'",
        ),
        (
            lambda p: np.save(p / "text-offsets.npy", np.zeros(6, np.int32)),
            r"text offsets are int32 \(6,\)",
        ),
        (
            lambda p: np.save(p / "text-offsets.npy", np.zeros(5, np.int64)),
            r"text offsets are int64 \(5,\)",
        ),
        (
            lambda p: np.save(p / "text-offsets.npy", np.load(p / "text-offsets.npy") + 1),
            "text offsets do not cover the texts in order",
        ),
        (
            lambda p: np.save(p / "text-offsets.npy", swapped(np.load(p / "text-offsets.npy"))),
            "text offsets do not cover the texts in order",
        ),
        (
            lambda p: (p / "texts.bin").write_bytes((p / "texts.bin").read_bytes() + b"x"),
            "text offsets do not cover the texts in order",
        ),
    ],
)
def test_damaged_indexes_are_refused(
    built: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    damage: Callable[[Path], object],
    message: str,
) -> None:
    path = edited(built, tmp_path)
    damage(path)
    with pytest.raises(DenseIndexError, match=message):
        DenseIndex(path)


@pytest.mark.parametrize("name", ["vectors.npy", "text-digests.npy"])
def test_verify_catches_changed_files(
    built: tuple[Path, dict[str, Any]], tmp_path: Path, name: str
) -> None:
    path = edited(built, tmp_path)
    array = np.load(path / name)
    array[0, 0] += 1
    np.save(path / name, array)
    DenseIndex(path)
    with pytest.raises(DenseIndexError, match="files do not match the manifest's digests"):
        DenseIndex(path, verify=True)


def swapped(offsets: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """The offsets with the second and third exchanged, so they no longer rise."""
    changed = offsets.copy()
    changed[[1, 2]] = changed[[2, 1]]
    return changed


# --- texts -------------------------------------------------------------------------------


def test_each_rows_text_is_kept(corpus: DenseSources, built: tuple[Path, dict[str, Any]]) -> None:
    index = DenseIndex(built[0], verify=True)
    assert index.has_texts
    assert [index.text(row) for row in range(5)] == [
        record.text() for record in example_records(corpus)
    ]
    for row in (-1, 5):
        with pytest.raises(DenseIndexError, match=f"row {row} is not in the index"):
            index.text(row)


def test_an_index_built_before_texts_opens_without_them(
    built: tuple[Path, dict[str, Any]], tmp_path: Path
) -> None:
    path = edited(built, tmp_path)
    strip_texts(path)
    index = DenseIndex(path, verify=True)
    assert not index.has_texts
    assert names(index, index.search(tiny_embedder().embed(["boost"], query=True), 1)[0])
    with pytest.raises(DenseIndexError, match="holds no texts; build it again"):
        index.text(0)


def test_a_damaged_text_is_caught_when_read(
    built: tuple[Path, dict[str, Any]], tmp_path: Path
) -> None:
    path = edited(built, tmp_path)
    data = bytearray((path / "texts.bin").read_bytes())
    data[0] ^= 1
    (path / "texts.bin").write_bytes(bytes(data))
    index = DenseIndex(path)
    assert index.text(1)
    with pytest.raises(DenseIndexError, match="the text of row 0 is damaged"):
        index.text(0)
    with pytest.raises(DenseIndexError, match="files do not match the manifest's digests"):
        DenseIndex(path, verify=True)


def test_a_text_that_is_not_utf8_is_refused(
    built: tuple[Path, dict[str, Any]], tmp_path: Path
) -> None:
    path = edited(built, tmp_path)
    offsets = np.load(path / "text-offsets.npy")
    data = (path / "texts.bin").read_bytes()
    bad = b"\xff"
    (path / "texts.bin").write_bytes(bad + data[offsets[1] :])
    np.save(path / "text-offsets.npy", np.concatenate([[0], offsets[1:] - offsets[1] + len(bad)]))
    digests = np.load(path / "text-digests.npy")
    digests[0] = np.frombuffer(hashlib.sha256(bad).digest(), np.uint8)
    np.save(path / "text-digests.npy", digests)
    with pytest.raises(DenseIndexError, match="row 0 is not UTF-8"):
        DenseIndex(path).text(0)


# --- reuse -------------------------------------------------------------------------------


def example_records(corpus: DenseSources) -> list[Record]:
    text = (corpus.example.path / "Example" / "Mechanics.lean").read_text(encoding="utf-8")
    twins = (corpus.example.path / "Example" / "Twins.lean").read_text(encoding="utf-8")
    source = corpus.sources[0]
    return [
        *records(source, "Example/Mechanics.lean", text),
        *records(source, "Example/Twins.lean", twins),
    ]


def test_a_build_copies_the_vectors_an_earlier_index_holds(
    corpus: DenseSources,
    built: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    earlier = DenseIndex(built[0], verify=True)
    counted: list[tuple[int, int]] = []

    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("nothing should be embedded")

    monkeypatch.setattr(Embedder, "embed", refuse)
    manifest = build(
        tiny_embedder(),
        corpus.sources,
        corpus.cache(),
        tmp_path / "again",
        previous=earlier,
        progress=lambda done, total: counted.append((done, total)),
    )
    taken = manifest["measurements"]
    assert (taken["embedded"], taken["reused"]) == (0, 5)
    assert taken["reused_from"] == built[1]["digest"]
    assert taken["per_second"] is None
    assert counted == []
    # Copied vectors make the same files as embedding them again.
    assert manifest["files"] == built[1]["files"]
    assert manifest["digest"] == built[1]["digest"]


def test_only_texts_the_earlier_index_lacks_are_embedded(
    corpus: DenseSources,
    built: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    earlier = DenseIndex(built[0])
    # Keep the rows of three texts only; the other two must be embedded.
    kept = edited(built, tmp_path)
    digests = np.array(earlier.digests)
    digests[[1, 3]] = 0
    np.save(kept / "text-digests.npy", digests)
    partial = DenseIndex(kept)
    embedded: list[str] = []
    original = Embedder.embed

    def spy(self: Embedder, texts: Any, **options: Any) -> Any:
        embedded.extend(texts)
        return original(self, texts, **options)

    monkeypatch.setattr(Embedder, "embed", spy)
    monkeypatch.setattr(dense_index, "EMBED_CHUNK", 1)
    progress: list[tuple[int, int]] = []
    manifest = build(
        tiny_embedder(batch_size=1),
        corpus.sources,
        corpus.cache(),
        tmp_path / "again",
        previous=partial,
        progress=lambda done, total: progress.append((done, total)),
    )
    texts = [record.text() for record in example_records(corpus)]
    assert sorted(embedded) == sorted([texts[1], texts[3]])
    assert progress == [(1, 2), (2, 2)]
    assert (manifest["measurements"]["embedded"], manifest["measurements"]["reused"]) == (2, 3)
    assert manifest["files"] == built[1]["files"]


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["parameters"].update(max_tokens=32),
        lambda d: d["model"].update(revision="1" * 40),
        lambda d: d["representation"].update(version=2),
    ],
)
def test_vectors_from_another_model_or_setting_are_not_reused(
    corpus: DenseSources,
    built: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    change: Callable[[dict[str, Any]], object],
) -> None:
    other = edited(built, tmp_path)
    rewrite(other / "manifest.json", change)
    earlier = DenseIndex(other)
    assert not reusable(earlier, tiny_embedder())
    manifest = build(
        tiny_embedder(), corpus.sources, corpus.cache(), tmp_path / "again", previous=earlier
    )
    taken = manifest["measurements"]
    assert (taken["embedded"], taken["reused"], taken["reused_from"]) == (5, 0, None)
    assert manifest["files"] == built[1]["files"]


def test_text_digests_are_sha256_of_utf8() -> None:
    found = text_digests(["a", "é", ""])
    assert found.dtype == np.uint8
    assert found.shape == (3, 32)
    for row, text in zip(found, ["a", "é", ""], strict=True):
        assert row.tobytes() == hashlib.sha256(text.encode()).digest()
    assert text_digests([]).shape == (0, 32)


def test_the_index_counts_how_often_each_name_is_used(built: tuple[Path, dict[str, Any]]) -> None:
    path, _ = built
    index = DenseIndex(path, verify=True)
    assert index.uses is not None
    assert index.uses.shape == (len(index.rows), 2)
    for row, (full, last) in zip(index.rows, index.uses, strict=True):
        # Every declaration writes at least its own name, and a last part is never rarer.
        assert int(last) >= 1
        assert int(full) <= int(last) or "." not in str(row[4])


def test_the_larger_models_vectors_are_built_copied_and_searched(
    corpus: DenseSources, built: tuple[Path, dict[str, Any]]
) -> None:
    path, _ = built
    first = DenseIndex(path)
    names_ = [str(row[4]) for row in first.rows]
    told = {names_[0]: "a described declaration"}
    large = Large(tiny_embedder(), told, "test descriptions", {})
    wide_path = corpus.root / "wide"
    manifest = build(tiny_embedder(), corpus.sources, corpus.cache(), wide_path, large=large)
    wide = DenseIndex(wide_path, verify=True)
    assert manifest["large"] == large.spec()
    assert wide.large is not None
    assert wide.large.dtype == np.float16
    assert wide.large.shape == (len(wide.rows), tiny_embedder().model.dimensions)
    texts = large.texts(names_, [first.text(r) for r in range(len(first.rows))])
    assert texts[0].startswith("a described declaration\n")
    expected = tiny_embedder().embed(texts).astype(np.float16)
    np.testing.assert_array_equal(np.asarray(wide.large), expected)
    assert manifest["measurements"]["large"]["embedded"] == len(texts)
    hits = wide.search_large(tiny_embedder().embed([texts[2]]), 1, [(0, len(wide.rows))])
    assert hits[0].row == 2
    # A later build copies every vector it already has, from the earlier index or a seed.
    again = build(
        tiny_embedder(),
        corpus.sources,
        corpus.cache(),
        corpus.root / "again",
        previous=wide,
        large=large,
    )
    assert again["measurements"]["large"] == {**again["measurements"]["large"], "embedded": 0}
    digests = np.asarray(wide.large_digests)
    seeded = Large(tiny_embedder(), told, "test descriptions", {digests[1].tobytes(): expected[1]})
    third = build(
        tiny_embedder(), corpus.sources, corpus.cache(), corpus.root / "third", large=seeded
    )
    assert third["measurements"]["large"]["reused"] == 1
    assert first.large is None
    with pytest.raises(DenseIndexError, match="larger model"):
        first.search_large(expected[:1].astype(np.float32), 1, [(0, 1)])
