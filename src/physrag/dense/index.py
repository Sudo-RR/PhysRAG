"""An exact-scan dense index: every declaration's vector, compared with every query.

An index is a directory of these files:

- ``vectors.npy``: one float32 unit vector per declaration, in NumPy's format;
- ``text-digests.npy``: the SHA-256 of each declaration's text, 32 bytes per row;
- ``texts.bin`` and ``text-offsets.npy``: each declaration's text in UTF-8, one after
  another, and where each starts, with the end as a last entry, for re-ranking;
- ``records.json``: each row's source, path, line, kind and name;
- ``large-vectors.npy`` and ``large-digests.npy``: optionally, a second, larger model's
  float16 unit vector of each row's text, after its description if it has one, and that
  text's SHA-256; the manifest's ``large`` names the model, its token limit and the
  descriptions;
- ``uses.npy``: for each row, how often its full name and its name's last part are written
  in the sources' text (:mod:`physrag.dense.uses`), two int32 a row;
- ``manifest.json``: the model's fingerprint, the representation, each source's commit
  and its rows, the SHA-256 of the other files, and measurements.

The texts and the use counts are optional: an index built before they were added opens and
searches as before, and reports that it has none.

Rows are grouped by source, so a query limited to some sources scans only their rows.
Search is a matrix product over blocks of rows read from a memory map: exact, with no
approximation to tune, so it is the reference a faster index is measured against. Ties
go to the lower row, so results are deterministic for a given machine and libraries.

A build given an earlier index built with the same model, representation and token limit
copies the vector of every text that index already holds, found by its digest, and embeds
only the rest (ADR 0005, decision 4).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import time
import traceback
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from physrag.benchmark.common import canonical_json, digest
from physrag.benchmark.lean_files import CorpusTooLarge, LeanFiles
from physrag.dense.embed import Embedder, Vectors
from physrag.dense.records import EXTRACTION, REPRESENTATION, Record, SourceRecords
from physrag.dense.uses import UseCounts
from physrag.documents import DocumentInvalid, parse_json, read_text
from physrag.registry.models import Source
from physrag.resolve.git import RemoteCache

SCHEMA_VERSION: Final = 2
MAX_FILE_BYTES: Final = 4 * 1024 * 1024
MAX_SOURCE_BYTES: Final = 1024 * 1024 * 1024
MAX_K: Final = 1000
BLOCK_ROWS: Final = 65_536
EMBED_CHUNK: Final = 4096
SAMPLE_SEED: Final = "physrag-dense-sample-1"
VECTORS: Final = "vectors.npy"
DIGESTS: Final = "text-digests.npy"
TEXTS: Final = "texts.bin"
OFFSETS: Final = "text-offsets.npy"
RECORDS: Final = "records.json"
USES: Final = "uses.npy"
LARGE: Final = "large-vectors.npy"
LARGE_DIGESTS: Final = "large-digests.npy"
MANIFEST: Final = "manifest.json"
DIGEST_BYTES: Final = 32
_HASH_CHUNK: Final = 8 * 1024 * 1024
_MAX_MANIFEST_BYTES: Final = 16 * 1024 * 1024
_MAX_RECORDS_BYTES: Final = 512 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Large:
    """What a build needs for the larger model's vectors: the model, the descriptions put
    before each row's text by full name, an identity for them, and vectors already made, by
    the SHA-256 of their text (a seed, such as a sharded run's), to copy rather than embed."""

    embedder: Embedder
    descriptions: Mapping[str, str]
    described_by: str
    seed: Mapping[bytes, NDArray[np.float16]]

    def spec(self) -> dict[str, Any]:
        return {
            "model": self.embedder.model.fingerprint(),
            "max_tokens": self.embedder.max_tokens,
            "descriptions": self.described_by,
        }

    def texts(self, names: Sequence[str], texts: Sequence[str]) -> list[str]:
        return [
            f"{told}\n{text}" if (told := self.descriptions.get(name)) else text
            for name, text in zip(names, texts, strict=True)
        ]


class DenseIndexError(Exception):
    """The index cannot be built, opened or searched as asked."""


@dataclass(frozen=True, slots=True)
class Hit:
    row: int
    score: float


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            hasher.update(chunk)
    return f"sha256:{hasher.hexdigest()}"


def measurements(**values: object) -> dict[str, object]:
    """Timings and sizes, with the machine they were taken on."""
    return {
        **values,
        "python": platform.python_version(),
        "platform": platform.platform(terse=True),
        "cpus": os.cpu_count(),
    }


def _sample_key(record: Record) -> str:
    """A declaration's place in the seeded sample order. It depends only on the seed and
    the declaration's source, path and line, as the task draw's order does."""
    key = f"{SAMPLE_SEED}\0{record.source}\0{record.path}\0{record.line}"
    return hashlib.sha256(key.encode()).hexdigest()


def _read_corpus(
    source: Source,
    cache: RemoteCache,
    ref: str,
    rows: list[Record],
    *,
    sample: int | None,
    max_file_bytes: int,
    max_source_bytes: int,
    uses: UseCounts,
) -> dict[str, object]:
    repository = cache.repository(source.url)
    commit = repository.resolve_ref(ref)
    try:
        files = LeanFiles(
            source,
            repository,
            commit,
            max_file_bytes=max_file_bytes,
            max_source_bytes=max_source_bytes,
        )
    except CorpusTooLarge as error:
        raise DenseIndexError(str(error)) from error
    corpus = SourceRecords(source)
    file_count = byte_count = 0
    for path, text, size in files.read():
        corpus.add(path, text)
        uses.add(text)
        file_count += 1
        byte_count += size
    found = corpus.all()
    first = len(rows)
    if sample is not None and len(found) > sample:
        ranked = sorted(range(len(found)), key=lambda index: _sample_key(found[index]))
        rows.extend(found[index] for index in sorted(ranked[:sample]))
    else:
        rows.extend(found)
    return {
        "source": source.id,
        "url": source.url,
        "commit": commit,
        "tree": files.tree,
        "roots": [root.module for root in source.roots],
        "exclude": list(source.exclude),
        "files": file_count,
        "bytes": byte_count,
        "declarations": len(found),
        "additive": corpus.added,
        "rows": [first, len(rows)],
        "skipped": [{"path": path, "reason": reason} for path, reason in files.skipped],
    }


def text_digests(texts: Sequence[str]) -> NDArray[np.uint8]:
    """The SHA-256 of each text's UTF-8 bytes, one row of 32 bytes per text."""
    joined = b"".join(hashlib.sha256(text.encode()).digest() for text in texts)
    return np.frombuffer(joined, dtype=np.uint8).reshape(len(texts), DIGEST_BYTES)


def _write_texts(texts: Sequence[str], texts_path: Path, offsets_path: Path) -> None:
    """Write the texts in UTF-8, one after another, and where each starts."""
    offsets = np.zeros(len(texts) + 1, dtype=np.int64)
    with texts_path.open("wb") as handle:
        for row, text in enumerate(texts):
            offsets[row + 1] = offsets[row] + handle.write(text.encode())
    np.save(offsets_path, offsets, allow_pickle=False)


def reusable(previous: DenseIndex, embedder: Embedder) -> bool:
    """Whether the earlier index's vectors are what ``embedder`` would make of the same
    texts: same model, representation and token limit."""
    manifest = previous.manifest
    return bool(
        manifest["model"] == embedder.model.fingerprint()
        and manifest["representation"] == REPRESENTATION
        and manifest["parameters"]["max_tokens"] == embedder.max_tokens
    )


def _reuse_map(digests: NDArray[np.uint8], previous: DenseIndex | None) -> dict[int, int]:
    """For each row whose text the earlier index holds, the earlier index's row."""
    if previous is None:
        return {}
    known: dict[bytes, int] = {}
    for row, digest_row in enumerate(previous.digests):
        known.setdefault(digest_row.tobytes(), row)
    found = ((row, known.get(digest_row.tobytes())) for row, digest_row in enumerate(digests))
    return {row: old for row, old in found if old is not None}


def _write_vectors(
    embedder: Embedder,
    texts: Sequence[str],
    path: Path,
    progress: Callable[[int, int], None] | None,
    reuse: Mapping[int, int],
    previous: NDArray[np.float32],
) -> float:
    """Write one vector per text into a NumPy file through a memory map: copied from
    ``previous`` for the rows in ``reuse``, embedded for the rest. Return the seconds it
    took. Texts are embedded in chunks of whole batches. On failure the map is released
    before the error leaves, because Windows cannot delete a file that is still mapped."""
    shape = (len(texts), embedder.model.dimensions)
    mapped = np.lib.format.open_memmap(path, mode="w+", dtype=np.float32, shape=shape)
    missing = [row for row in range(len(texts)) if row not in reuse]
    done = 0

    def advance(count: int) -> None:
        nonlocal done
        done += count
        if progress:
            progress(done, len(missing))

    started = time.perf_counter()
    try:
        if reuse:
            new_rows = np.fromiter(reuse.keys(), dtype=np.intp, count=len(reuse))
            old_rows = np.fromiter(reuse.values(), dtype=np.intp, count=len(reuse))
            for start in range(0, len(new_rows), BLOCK_ROWS):
                end = start + BLOCK_ROWS
                mapped[new_rows[start:end]] = previous[old_rows[start:end]]
        step = embedder.batch_size * max(1, EMBED_CHUNK // embedder.batch_size)
        for start in range(0, len(missing), step):
            rows = missing[start : start + step]
            mapped[rows] = embedder.embed([texts[row] for row in rows], progress=advance)
        mapped.flush()
    except BaseException as error:
        del mapped
        traceback.clear_frames(error.__traceback__)
        raise
    return time.perf_counter() - started


def _write_large(
    large: Large,
    names: Sequence[str],
    texts: Sequence[str],
    folder: Path,
    previous: DenseIndex | None,
    progress: Callable[[int, int], None] | None,
) -> dict[str, Any]:
    """Write the larger model's vectors and their texts' digests, copying each vector that
    ``previous``, built with the same model and descriptions, or the seed already holds."""
    wide_texts = large.texts(names, texts)
    digests = text_digests(wide_texts)
    np.save(folder / LARGE_DIGESTS, digests, allow_pickle=False)
    known: dict[bytes, NDArray[np.float16]] = dict(large.seed)
    if (
        previous is not None
        and previous.large is not None
        and previous.large_digests is not None
        and previous.manifest.get("large") == large.spec()
    ):
        for row, digest_row in enumerate(previous.large_digests):
            known.setdefault(digest_row.tobytes(), previous.large[row])
    width = large.embedder.model.dimensions
    mapped = np.lib.format.open_memmap(
        folder / LARGE, mode="w+", dtype=np.float16, shape=(len(wide_texts), width)
    )
    missing: list[int] = []
    for row, digest_row in enumerate(digests):
        vector = known.get(digest_row.tobytes())
        if vector is None or vector.shape != (width,):
            missing.append(row)
        else:
            mapped[row] = vector
    started = time.perf_counter()
    done = 0
    try:
        for start in range(0, len(missing), EMBED_CHUNK):
            rows = missing[start : start + EMBED_CHUNK]
            mapped[rows] = large.embedder.embed([wide_texts[row] for row in rows]).astype(
                np.float16
            )
            done += len(rows)
            if progress:
                progress(done, len(missing))
        mapped.flush()
    except BaseException as error:
        del mapped
        traceback.clear_frames(error.__traceback__)
        raise
    del mapped
    took = time.perf_counter() - started
    return {
        "files": (LARGE, LARGE_DIGESTS),
        "measured": {
            "embedded": len(missing),
            "reused": len(wide_texts) - len(missing),
            "seconds": round(took, 3),
        },
    }


def build(
    embedder: Embedder,
    sources: Sequence[Source],
    cache: RemoteCache,
    out_dir: Path,
    *,
    commits: Mapping[str, str] | None = None,
    sample: int | None = None,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_source_bytes: int = MAX_SOURCE_BYTES,
    progress: Callable[[int, int], None] | None = None,
    previous: DenseIndex | None = None,
    large: Large | None = None,
) -> dict[str, Any]:
    """Embed every declaration under the sources' roots and write the index to
    ``out_dir``, which must not exist. It is written beside it first and moved into place
    when complete. ``sample`` keeps a seeded random sample of at most that many
    declarations from each source, in their order, to measure a model without embedding
    everything. ``progress`` is told how many declarations are embedded, of how many need
    it. If ``previous`` is :func:`reusable`, each text it holds is copied, not embedded.
    ``large`` adds the larger model's vectors, copied where ``previous`` or its seed has them."""
    if out_dir.exists():
        raise DenseIndexError(f"{out_dir.as_posix()} already exists")
    if sample is not None and sample < 1:
        raise DenseIndexError("sample must be at least 1")
    commits = commits or {}
    unknown = sorted(set(commits) - {source.id for source in sources})
    if unknown:
        raise DenseIndexError(f"pins name sources that are not indexed: {unknown}")

    started = time.perf_counter()
    rows: list[Record] = []
    uses = UseCounts()
    corpora = [
        _read_corpus(
            source,
            cache,
            commits.get(source.id, source.ref),
            rows,
            sample=sample,
            max_file_bytes=max_file_bytes,
            max_source_bytes=max_source_bytes,
            uses=uses,
        )
        for source in sources
    ]
    read_seconds = time.perf_counter() - started

    partial = out_dir.with_name(out_dir.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    try:
        records_bytes = canonical_json(
            {"schema_version": SCHEMA_VERSION, "rows": [row.to_json() for row in rows]}
        )
        (partial / RECORDS).write_bytes(records_bytes)
        names = [row.name for row in rows]
        np.save(partial / USES, uses.of(names), allow_pickle=False)
        del uses
        texts = [row.text() for row in rows]
        del rows
        digests = text_digests(texts)
        np.save(partial / DIGESTS, digests, allow_pickle=False)
        _write_texts(texts, partial / TEXTS, partial / OFFSETS)
        donor = previous if previous is not None and reusable(previous, embedder) else None
        reuse = _reuse_map(digests, donor)
        dimensions = embedder.model.dimensions
        earlier = donor.vectors if donor is not None else np.empty((0, dimensions), np.float32)
        embed_seconds = _write_vectors(embedder, texts, partial / VECTORS, progress, reuse, earlier)
        embedded = len(texts) - len(reuse)
        wide: dict[str, Any] = {}
        if large is not None:
            wide = _write_large(large, names, texts, partial, previous, progress)
        core: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "kind": "dense-index",
            "model": embedder.model.fingerprint(),
            "representation": dict(REPRESENTATION),
            "extraction": dict(EXTRACTION),
            "parameters": {
                "max_tokens": embedder.max_tokens,
                "max_file_bytes": max_file_bytes,
                "sample": None if sample is None else {"per_source": sample, "seed": SAMPLE_SEED},
            },
            "corpus": corpora,
            "count": len(texts),
            "files": {
                VECTORS: _sha256(partial / VECTORS),
                DIGESTS: _sha256(partial / DIGESTS),
                TEXTS: _sha256(partial / TEXTS),
                OFFSETS: _sha256(partial / OFFSETS),
                RECORDS: digest(records_bytes),
                USES: _sha256(partial / USES),
                **{name: _sha256(partial / name) for name in wide.get("files", ())},
            },
        }
        if large is not None:
            core["large"] = large.spec()
        manifest = {
            **core,
            "digest": digest(canonical_json(core)),
            "measurements": measurements(
                read_seconds=round(read_seconds, 3),
                embed_seconds=round(embed_seconds, 3),
                embedded=embedded,
                reused=len(reuse),
                reused_from=None if donor is None else donor.manifest["digest"],
                per_second=round(embedded / embed_seconds, 1) if embedded else None,
                large=wide.get("measured"),
                batch_size=embedder.batch_size,
                bytes={
                    VECTORS: (partial / VECTORS).stat().st_size,
                    DIGESTS: (partial / DIGESTS).stat().st_size,
                    TEXTS: (partial / TEXTS).stat().st_size,
                    OFFSETS: (partial / OFFSETS).stat().st_size,
                    RECORDS: len(records_bytes),
                    USES: (partial / USES).stat().st_size,
                },
            ),
        }
        text = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        (partial / MANIFEST).write_bytes(text.encode())
        partial.rename(out_dir)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    return manifest


def _open_texts(
    path: Path, manifest: Mapping[str, Any], count: int
) -> tuple[NDArray[np.uint8], NDArray[np.int64]] | None:
    """The index's texts and their offsets, checked to cover the texts file in order; None
    if its manifest lists no texts, as in an index built before they were added."""
    if TEXTS not in manifest["files"]:
        return None
    offsets = np.load(path / OFFSETS, mmap_mode="r", allow_pickle=False)
    if offsets.dtype != np.int64 or offsets.shape != (count + 1,):
        raise ValueError(f"text offsets are {offsets.dtype} {offsets.shape}")
    size = (path / TEXTS).stat().st_size
    steps = np.diff(offsets)
    if offsets[0] != 0 or offsets[-1] != size or bool((steps < 0).any()):
        raise ValueError("text offsets do not cover the texts in order")
    if size == 0:
        return np.empty(0, dtype=np.uint8), offsets
    return np.memmap(path / TEXTS, dtype=np.uint8, mode="r"), offsets


def _source_ranges(manifest: dict[str, Any], count: int) -> dict[str, tuple[int, int]]:
    """Each source's rows, checked to run in order and cover the index exactly."""
    ranges: dict[str, tuple[int, int]] = {}
    expected = 0
    for corpus in manifest["corpus"]:
        low, high = (int(bound) for bound in corpus["rows"])
        if low != expected or high < low or corpus["source"] in ranges:
            raise ValueError("source rows overlap or leave gaps")
        ranges[str(corpus["source"])] = (low, high)
        expected = high
    if expected != count:
        raise ValueError(f"source rows cover {expected} of {count} rows")
    return ranges


class DenseIndex:
    """An index opened for search. The vectors stay on disk, memory-mapped read-only."""

    def __init__(self, path: Path, *, verify: bool = False) -> None:
        """Open the index at ``path``. Its shape, row count and source rows are always
        checked against the manifest; with ``verify``, so are the digests of its files."""
        shown = path.as_posix()
        try:
            manifest = parse_json(read_text(path / MANIFEST, _MAX_MANIFEST_BYTES), "manifest")
            if not isinstance(manifest, dict):
                raise TypeError("expected a JSON object")
            if manifest.get("schema_version") != SCHEMA_VERSION or manifest.get("kind") != (
                "dense-index"
            ):
                raise ValueError(
                    f"not a version {SCHEMA_VERSION} dense index; build it again with this version"
                )
            records_text = read_text(path / RECORDS, _MAX_RECORDS_BYTES, "records")
            rows = parse_json(records_text, "records")
            vectors = np.load(path / VECTORS, mmap_mode="r", allow_pickle=False)
            digests = np.load(path / DIGESTS, mmap_mode="r", allow_pickle=False)
            if not isinstance(rows, dict):
                raise TypeError("expected JSON objects")
            count = int(manifest["count"])
            dimensions = int(manifest["model"]["dimensions"])
            table = rows["rows"]
            if vectors.dtype != np.float32 or vectors.shape != (count, dimensions):
                raise ValueError(
                    f"vectors are {vectors.dtype} {vectors.shape}; the manifest says "
                    f"float32 {(count, dimensions)}"
                )
            if digests.dtype != np.uint8 or digests.shape != (count, DIGEST_BYTES):
                raise ValueError(f"text digests are {digests.dtype} {digests.shape}")
            if not isinstance(table, list) or len(table) != count:
                raise ValueError(f"the records do not hold {count} rows")
            ranges = _source_ranges(manifest, count)
            texts = _open_texts(path, manifest, count)
            uses = None
            if USES in manifest["files"]:
                uses = np.load(path / USES, mmap_mode="r", allow_pickle=False)
                if uses.dtype != np.int32 or uses.shape != (count, 2):
                    raise ValueError(f"use counts are {uses.dtype} {uses.shape}")
            checked = (RECORDS, VECTORS, DIGESTS) + (() if texts is None else (TEXTS, OFFSETS))
            checked += () if uses is None else (USES,)
            large = large_digests = None
            if LARGE in manifest["files"]:
                width = int(manifest["large"]["model"]["dimensions"])
                large = np.load(path / LARGE, mmap_mode="r", allow_pickle=False)
                large_digests = np.load(path / LARGE_DIGESTS, mmap_mode="r", allow_pickle=False)
                if large.dtype != np.float16 or large.shape != (count, width):
                    raise ValueError(f"large vectors are {large.dtype} {large.shape}")
                if large_digests.dtype != np.uint8 or large_digests.shape != (count, DIGEST_BYTES):
                    raise ValueError(f"large digests are {large_digests.dtype}")
                checked += (LARGE, LARGE_DIGESTS)
            expected = {name: str(manifest["files"][name]) for name in checked}
        except DocumentInvalid as invalid:
            problems = "; ".join(problem.message for problem in invalid.problems)
            raise DenseIndexError(f"{shown} is not a readable index: {problems}") from invalid
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise DenseIndexError(f"{shown} is not a readable index: {error}") from error
        if verify and (
            digest(records_text.encode()) != expected[RECORDS]
            or any(_sha256(path / name) != expected[name] for name in checked[1:])
        ):
            raise DenseIndexError(f"{shown}: files do not match the manifest's digests")
        self.path = path
        self.manifest: dict[str, Any] = manifest
        self.rows: list[list[Any]] = table
        self.vectors: NDArray[np.float32] = vectors
        self.digests: NDArray[np.uint8] = digests
        self.ranges = ranges
        self._texts = texts
        self.uses: NDArray[np.int32] | None = uses
        self.large: NDArray[np.float16] | None = large
        """The larger model's vectors, if the index holds them."""
        self.large_digests: NDArray[np.uint8] | None = large_digests
        """How often each row's full name and last part are used, if the index holds it."""

    @property
    def has_texts(self) -> bool:
        """Whether the index holds its declarations' texts, which re-ranking needs."""
        return self._texts is not None

    def text(self, row: int) -> str:
        """The text that was embedded for ``row``, checked against its digest."""
        if self._texts is None:
            raise DenseIndexError(f"{self.path.as_posix()} holds no texts; build it again")
        if not 0 <= row < len(self.rows):
            raise DenseIndexError(f"row {row} is not in the index")
        data, offsets = self._texts
        raw = bytes(data[int(offsets[row]) : int(offsets[row + 1])])
        if hashlib.sha256(raw).digest() != self.digests[row].tobytes():
            raise DenseIndexError(f"{self.path.as_posix()}: the text of row {row} is damaged")
        try:
            return raw.decode()
        except UnicodeDecodeError as error:
            raise DenseIndexError(f"{self.path.as_posix()}: row {row} is not UTF-8") from error

    def search(
        self,
        queries: Vectors,
        k: int,
        *,
        sources: Sequence[Collection[str] | None] | None = None,
    ) -> list[list[Hit]]:
        """The best ``k`` rows for each query vector, best first. ``sources[i]`` limits
        query ``i`` to those sources; None searches every source."""
        self._check(queries, k)
        limits = list(sources) if sources is not None else [None] * len(queries)
        if len(limits) != len(queries):
            raise DenseIndexError("give one source limit per query")
        groups: dict[frozenset[str] | None, list[int]] = {}
        for index, limit in enumerate(limits):
            groups.setdefault(None if limit is None else frozenset(limit), []).append(index)
        found: dict[int, list[Hit]] = {}
        for limit, members in groups.items():
            spans = (
                [(0, len(self.rows))]
                if limit is None
                else sorted(self.ranges[source] for source in limit if source in self.ranges)
            )
            hits = self._scan(queries[members], k, spans)
            found.update(zip(members, hits, strict=True))
        return [found[index] for index in range(len(queries))]

    def search_spans(
        self, queries: Vectors, k: int, spans: Sequence[tuple[int, int]]
    ) -> list[list[Hit]]:
        """The best ``k`` rows for each query vector among the rows ``low`` to ``high - 1``
        of each span, best first. Spans must not overlap."""
        self._check(queries, k)
        ordered = sorted(spans)
        end = 0
        for low, high in ordered:
            if not end <= low <= high <= len(self.rows):
                raise DenseIndexError("spans must lie within the index and not overlap")
            end = high
        return self._scan(queries, k, ordered)

    def _check(self, queries: Vectors, k: int) -> None:
        if not 1 <= k <= MAX_K:
            raise DenseIndexError(f"k must be between 1 and {MAX_K}")
        if queries.ndim != 2 or queries.shape[1] != self.vectors.shape[1]:
            raise DenseIndexError(f"queries must have shape (n, {self.vectors.shape[1]})")

    def search_large(self, query: Vectors, k: int, spans: Sequence[tuple[int, int]]) -> list[Hit]:
        """The best ``k`` rows of the spans by the larger model's vectors, for one query vector
        of that model, best first."""
        if self.large is None:
            raise DenseIndexError(f"{self.path.as_posix()} holds no larger model's vectors")
        if not 1 <= k <= MAX_K:
            raise DenseIndexError(f"k must be between 1 and {MAX_K}")
        if query.ndim != 2 or query.shape != (1, self.large.shape[1]):
            raise DenseIndexError(f"the query must have shape (1, {self.large.shape[1]})")
        return self._scan(query, k, sorted(spans), self.large)[0]

    def _scan(
        self,
        queries: Vectors,
        k: int,
        spans: Sequence[tuple[int, int]],
        matrix: NDArray[Any] | None = None,
    ) -> list[list[Hit]]:
        source = self.vectors if matrix is None else matrix
        rows: list[list[NDArray[np.intp]]] = [[] for _ in range(len(queries))]
        scores: list[list[NDArray[np.float32]]] = [[] for _ in range(len(queries))]
        for low, high in spans:
            for start in range(low, high, BLOCK_ROWS):
                end = min(start + BLOCK_ROWS, high)
                block = np.asarray(source[start:end], dtype=np.float32)
                products = block @ queries.T
                for column in range(len(queries)):
                    column_scores = products[:, column]
                    if len(column_scores) > k:
                        # Every row tied with the k-th best is kept, so the final order,
                        # which breaks ties by row, never depends on the partition.
                        cut = len(column_scores) - k
                        threshold = np.partition(column_scores, cut)[cut]
                        chosen = np.flatnonzero(column_scores >= threshold)
                    else:
                        chosen = np.arange(len(column_scores))
                    rows[column].append(chosen + start)
                    scores[column].append(column_scores[chosen])
        results: list[list[Hit]] = []
        for column in range(len(queries)):
            if not rows[column]:
                results.append([])
                continue
            candidate_rows = np.concatenate(rows[column])
            candidate_scores = np.concatenate(scores[column])
            order = np.lexsort((candidate_rows, -candidate_scores))[:k]
            results.append([Hit(int(candidate_rows[i]), float(candidate_scores[i])) for i in order])
        return results
