"""``physrag dense``: fetch a pinned model, build an index, package it for a release or
download a published one, search it.

Imported only when a ``dense`` command runs, so the rest of the CLI works without the
``dense`` extra.
"""

from __future__ import annotations

import datetime
import json
import math
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, TextIO

import numpy as np
from numpy.typing import NDArray

from physrag.benchmark.common import canonical_json, clean, digest
from physrag.benchmark.queries import QuerySet
from physrag.dense import embed, rerank
from physrag.dense.download import DownloadError, download, find_hub_index, find_release
from physrag.dense.embed import Embedder
from physrag.dense.index import DenseIndex, DenseIndexError, Large, build, measurements
from physrag.dense.models import (
    DESCRIPTIONS,
    LARGE_MODEL,
    MODELS,
    RERANK_MODEL,
    RERANKERS,
    EmbeddingModel,
    ModelError,
    ModelFile,
    Opener,
    RerankerModel,
    fetch,
    open_https,
    pinned,
)
from physrag.dense.release import PackageError, package
from physrag.dense.rerank import Reranker
from physrag.dense.store import IndexStore, StoreError, live_index
from physrag.dense.update import update
from physrag.lookup.descriptions import descriptions_by_name
from physrag.lookup.engine import Lookup, LookupFailed
from physrag.lookup.order import LookupOrder
from physrag.registry.models import Source
from physrag.resolve.git import GitError, RemoteCache

REPORT_SCHEMA_VERSION: Final = 1
MODELS_CACHE: Final = "models"
SNAPSHOT_CACHE: Final = "snapshots"
_PROGRESS_STEPS: Final = 20


def load_embedder(
    model: EmbeddingModel, models_dir: Path, max_tokens: int, batch_size: int, threads: int | None
) -> Embedder:
    """The model's embedder. Tests replace this to run without the model's files."""
    return embed.load(
        model, models_dir, max_tokens=max_tokens, batch_size=batch_size, threads=threads
    )


def load_reranker(model: RerankerModel, models_dir: Path, threads: int | None) -> Reranker:
    """The model's reranker. Tests replace this to run without the model's files."""
    return rerank.load(model, models_dir, threads=threads)


class LazyReranker:
    """The pinned reranker, loaded the first time it scores, so a lookup by exact name
    never loads it."""

    def __init__(self, *, threads: int | None, cache_dir: Path) -> None:
        self.model = RERANKERS[RERANK_MODEL]
        self._threads = threads
        self._models_dir = cache_dir / MODELS_CACHE
        self._loaded: Reranker | None = None

    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        if self._loaded is None:
            self._loaded = load_reranker(self.model, self._models_dir, self._threads)
        return self._loaded.scores(query, texts)


def fetch_models(model_ids: Sequence[str], *, cache_dir: Path, out: TextIO) -> int:
    """Fetch each named model's pinned files, checking every one."""
    models_dir = cache_dir / MODELS_CACHE

    def report(file: ModelFile, status: str) -> None:
        out.write(f"  {file.path}: {status}, {file.size} bytes, sha256 {file.sha256[:12]}…\n")

    for model_id in model_ids:
        model = pinned()[model_id]
        out.write(f"{model.id} ({model.licence}) at {model.repository}@{model.revision[:12]}\n")
        try:
            directory = fetch(model, models_dir, opener=open_https, progress=report)
        except (ModelError, OSError) as error:
            out.write(f"error: {error}\n")
            return 1
        out.write(f"  in {directory.as_posix()}\n")
    return 0


def _progress(out: TextIO) -> Callable[[int, int], None]:
    started = time.perf_counter()
    shown = 0

    def report(done: int, total: int) -> None:
        nonlocal shown
        step = math.floor(done * _PROGRESS_STEPS / total)
        if step > shown:
            shown = step
            rate = done / max(time.perf_counter() - started, 1e-9)
            out.write(f"  embedded {done} of {total} ({rate:.1f} per second)\n")
            out.flush()

    return report


def build_index(
    model_id: str,
    sources: Sequence[Source],
    out_dir: Path,
    *,
    pins: Mapping[str, str],
    max_tokens: int,
    batch_size: int,
    threads: int | None,
    cache_dir: Path,
    out: TextIO,
    sample: int | None = None,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Embed the sources' declarations with the model and write an index. With ``sample``,
    embed at most that many declarations from each source, chosen by a fixed seed, to
    measure a model without embedding everything. ``protocols`` and ``url_map`` are for
    tests."""
    model = MODELS[model_id]
    try:
        embedder = load_embedder(model, cache_dir / MODELS_CACHE, max_tokens, batch_size, threads)
    except ModelError as error:
        out.write(f"error: {error}\n")
        return 1
    cache = RemoteCache(
        cache_dir / SNAPSHOT_CACHE, protocols=protocols, url_map=dict(url_map or {}), partial=False
    )
    out.write(f"Indexing {', '.join(source.id for source in sources)} with {model.id}.\n")
    try:
        manifest = build(
            embedder,
            sources,
            cache,
            out_dir,
            commits=pins,
            sample=sample,
            progress=_progress(out),
        )
    except (GitError, DenseIndexError, ModelError) as error:
        out.write(f"error: {error}\n")
        return 1
    for corpus in manifest["corpus"]:
        low, high = corpus["rows"]
        found = corpus["declarations"]
        counted = f"{found} declaration(s)"
        if high - low != found:
            counted += f", {high - low} sampled"
        out.write(
            f"{corpus['source']}: {corpus['commit'][:12]}, {corpus['files']} file(s), "
            f"{counted}, {len(corpus['skipped'])} skipped\n"
        )
    taken = manifest["measurements"]
    out.write(
        f"Wrote {out_dir.as_posix()}: {manifest['count']} vectors of {model.dimensions} "
        f"dimensions, {taken['bytes']['vectors.npy']} bytes, embedded in "
        f"{taken['embed_seconds']} s.\ndigest {manifest['digest']}\n"
    )
    return 0


def _fits(order: LookupOrder, sources: Sequence[Source]) -> Callable[[DenseIndex], None]:
    """A check that every row of a new index falls in a library of the lookup order."""

    def check(index: DenseIndex) -> None:
        try:
            Lookup(index, order, sources)
        except LookupFailed as error:
            raise DenseIndexError(f"the new index does not fit the lookup order: {error}") from None

    return check


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


def large_spec(cache_dir: Path, threads: int | None, seed: Path | None) -> Large:
    """The larger model, one text at a time, Mathlib's descriptions and the seed, if any.
    One at a time, because the 8-bit model scales activations over a whole batch, so a
    vector would depend on what it was batched with."""
    model = MODELS[LARGE_MODEL]
    embedder = load_embedder(model, cache_dir / MODELS_CACHE, model.max_tokens, 1, threads)
    (file,) = DESCRIPTIONS.files
    known: dict[bytes, NDArray[np.float16]] = {}
    for path in sorted(seed.rglob("*.npz")) if seed is not None else ():
        with np.load(path, allow_pickle=False) as part:
            digests, vectors = part["digests"], part["vectors"]
            if digests.shape != (len(vectors), 32) or vectors.shape[1:] != (model.dimensions,):
                raise DenseIndexError(f"{path.as_posix()}: not a seed of {model.id}'s vectors")
            for digest_row, vector in zip(digests, vectors.astype(np.float16), strict=True):
                known[digest_row.tobytes()] = vector
    return Large(
        embedder,
        descriptions_by_name(cache_dir / MODELS_CACHE),
        f"{DESCRIPTIONS.id} sha256:{file.sha256}",
        known,
    )


def update_store(
    model_id: str,
    sources: Sequence[Source],
    store_dir: Path,
    *,
    order: LookupOrder,
    registered: Sequence[Source],
    pins: Mapping[str, str],
    keep: int,
    max_tokens: int,
    batch_size: int,
    threads: int | None,
    cache_dir: Path,
    report: Path | None,
    out: TextIO,
    now: Callable[[], datetime.datetime] = _now,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
    large: bool = False,
    large_seed: Path | None = None,
) -> int:
    """Bring the store's live index up to date with the sources (ADR 0005, decision 4).
    A new index goes live only if every row fits the lookup order of the ``registered``
    sources. ``now``, ``protocols`` and ``url_map`` are for tests."""
    model = MODELS[model_id]
    try:
        embedder = load_embedder(model, cache_dir / MODELS_CACHE, max_tokens, batch_size, threads)
        wide = None if not large else large_spec(cache_dir, threads, large_seed)
    except (ModelError, DenseIndexError) as error:
        out.write(f"error: {error}\n")
        return 1
    cache = RemoteCache(
        cache_dir / SNAPSHOT_CACHE, protocols=protocols, url_map=dict(url_map or {}), partial=False
    )
    out.write(
        f"Updating {store_dir.as_posix()} with {model.id}: "
        f"{', '.join(source.id for source in sources)}.\n"
    )
    try:
        result = update(
            IndexStore(store_dir),
            embedder,
            sources,
            cache,
            pins=pins,
            keep=keep,
            check=_fits(order, registered),
            now=now,
            progress=_progress(out),
            large=wide,
        )
    except (GitError, DenseIndexError, ModelError, StoreError) as error:
        out.write(f"error: {error}\n")
        return 1
    for source_id, commit in result.commits.items():
        before = result.before.get(source_id)
        if before == commit:
            out.write(f"  {source_id}: at {commit[:12]}\n")
        elif before is None:
            out.write(f"  {source_id}: new, at {commit[:12]}\n")
        else:
            out.write(f"  {source_id}: {before[:12]} -> {commit[:12]}\n")
    if result.status == "current":
        out.write(f"Up to date: {result.index.name} is live, with {result.count} rows.\n")
    else:
        out.write(
            f"Updated: {result.index.name} is live, with {result.count} rows: "
            f"{result.embedded} embedded, {result.reused} reused from the last index, in "
            f"{result.seconds:.1f} s.\n"
        )
    for name in result.pruned:
        out.write(f"Removed {name}.\n")
    if report is not None:
        report.parent.mkdir(parents=True, exist_ok=True)
        with report.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(result.to_json(), indent=2, sort_keys=True) + "\n")
    return 0


def roll_back(store_dir: Path, *, out: TextIO) -> int:
    """Make the store's previous index live again."""
    try:
        pointer = IndexStore(store_dir).roll_back()
    except StoreError as error:
        out.write(f"error: {error}\n")
        return 1
    out.write(f"Switched back: {pointer.current} is live; {pointer.previous} is the previous.\n")
    return 0


def download_store(
    store_dir: Path,
    *,
    repository: str,
    release: str | None,
    order: LookupOrder,
    registered: Sequence[Source],
    keep: int,
    out: TextIO,
    dataset: str | None = None,
    revision: str | None = None,
    now: Callable[[], datetime.datetime] = _now,
    opener: Opener | None = None,
) -> int:
    """Make the newest index the scheduled rebuild published the store's live index: from the
    Hugging Face ``dataset`` at ``revision`` (ADR 0009), or, if it can't be found there and no
    revision was asked for, the newest GitHub release; the ``release`` named skips Hugging
    Face (ADR 0005, decision 4). It goes live only if this version pins its model and every
    row fits the lookup order of the ``registered`` sources. ``now`` and ``opener`` are for
    tests."""
    fits = _fits(order, registered)

    def check(index: DenseIndex) -> None:
        index_model(index)
        fits(index)

    def report(name: str, size: int) -> None:
        out.write(f"  {name}: {size / 1e6:.1f} MB\n")

    chosen = open_https if opener is None else opener
    try:
        found = None
        if release is None and dataset:
            try:
                found = find_hub_index(dataset, revision=revision, opener=chosen)
            except DownloadError as error:
                if revision is not None:
                    raise
                out.write(f"Not on Hugging Face ({error}); reading GitHub releases.\n")
        if found is None:
            found = find_release(repository, tag=release, opener=chosen)
            where = repository
        else:
            where = f"{dataset} at {found.commit}"
        out.write(f"Downloading {found.tag} from {where} into {store_dir.as_posix()}.\n")
        result = download(
            IndexStore(store_dir),
            found,
            check=check,
            keep=keep,
            now=now,
            opener=chosen,
            progress=report,
        )
    except (DownloadError, DenseIndexError, ModelError, StoreError) as error:
        out.write(f"error: {error}\n")
        return 1
    if result.status == "current":
        out.write(f"Up to date: {result.index.name} is live, with {result.count} rows.\n")
    else:
        out.write(
            f"Downloaded: {result.index.name} is live, with {result.count} rows: "
            f"{result.received / 1e6:.1f} MB in {result.seconds:.1f} s.\n"
        )
    for name in result.pruned:
        out.write(f"Removed {name}.\n")
    return 0


def package_store(
    store_dir: Path,
    out_dir: Path,
    *,
    order: LookupOrder,
    registered: Sequence[Source],
    out: TextIO,
) -> int:
    """Write the store's live index, its tag and its release notes to ``out_dir`` for the
    scheduled rebuild's publish job (ADR 0005, decision 4). Only an index that
    ``physrag dense download`` would take is packaged."""
    fits = _fits(order, registered)

    def check(index: DenseIndex) -> None:
        index_model(index)
        fits(index)

    try:
        packed = package(IndexStore(store_dir), registered, out_dir, check=check)
    except (PackageError, DenseIndexError, ModelError, StoreError) as error:
        out.write(f"error: {error}\n")
        return 1
    out.write(
        f"Packaged {packed.tag} into {packed.path.as_posix()}: {packed.count} rows, "
        f"{packed.size / 1e6:.1f} MB.\n"
    )
    return 0


def _percentile(values: Sequence[float], share: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)) - 1, 0)]


def _latency(seconds: Sequence[float]) -> dict[str, float]:
    """Nearest-rank percentiles, in milliseconds. A query set has at least one query."""
    milliseconds = [value * 1000 for value in seconds]
    return {
        "p50": round(_percentile(milliseconds, 0.5), 2),
        "p95": round(_percentile(milliseconds, 0.95), 2),
        "max": round(max(milliseconds), 2),
    }


def index_model(index: DenseIndex) -> EmbeddingModel:
    """The model the index was built with, if this version pins exactly that model."""
    model = MODELS.get(str(index.manifest["model"]["id"]))
    if model is None or model.fingerprint() != index.manifest["model"]:
        raise ModelError(f"{index.path.as_posix()} was built with a model this version lacks")
    return model


def query_embedder(
    index: DenseIndex, model: EmbeddingModel, *, threads: int | None, cache_dir: Path
) -> Embedder:
    """An embedder for queries against the index, one query per call."""
    max_tokens = int(index.manifest["parameters"]["max_tokens"])
    return load_embedder(model, cache_dir / MODELS_CACHE, max_tokens, 1, threads)


def _open_index(
    index_dir: Path, *, verify: bool, threads: int | None, cache_dir: Path
) -> tuple[DenseIndex, Embedder, float, float]:
    started = time.perf_counter()
    index = DenseIndex(live_index(index_dir), verify=verify)
    opened = time.perf_counter() - started
    model = index_model(index)
    started = time.perf_counter()
    embedder = query_embedder(index, model, threads=threads, cache_dir=cache_dir)
    return index, embedder, opened, time.perf_counter() - started


def _hit_json(index: DenseIndex, rank: int, row: int, score: float) -> dict[str, Any]:
    source, path, line, kind, name = index.rows[row]
    return {
        "rank": rank,
        "source": source,
        "path": path,
        "line": line,
        "kind": kind,
        "name": name,
        "score": round(score, 4),
    }


def search_text(
    index_dir: Path,
    text: str,
    *,
    k: int,
    sources: Collection[str] | None,
    verify: bool,
    threads: int | None,
    cache_dir: Path,
    out: TextIO,
) -> int:
    """Search the index for one text and print the hits."""
    try:
        index, embedder, _, _ = _open_index(
            index_dir, verify=verify, threads=threads, cache_dir=cache_dir
        )
        unknown = sorted(set(sources or ()) - set(index.ranges))
        if unknown:
            raise DenseIndexError(f"--source {', '.join(unknown)}: not in this index")
        hits = index.search(embedder.embed([text], query=True), k, sources=[sources])[0]
    except (DenseIndexError, ModelError, StoreError) as error:
        out.write(f"error: {error}\n")
        return 1
    for rank, hit in enumerate(hits, start=1):
        found = _hit_json(index, rank, hit.row, hit.score)
        out.write(
            f"{rank:>3}  {hit.score:.4f}  {found['source']}  {found['kind']} "
            f"{clean(str(found['name']))}  {clean(str(found['path']), 300)}:{found['line']}\n"
        )
    if not hits:
        out.write("No results.\n")
    return 0


def run_queries(
    index_dir: Path,
    query_set: QuerySet,
    out_path: Path,
    *,
    k: int,
    verify: bool,
    threads: int | None,
    cache_dir: Path,
    out: TextIO,
) -> int:
    """Run a query set against the index, one query at a time so each is timed as an
    agent would see it, and write a report shaped like baseline A's."""
    try:
        index, embedder, open_seconds, model_seconds = _open_index(
            index_dir, verify=verify, threads=threads, cache_dir=cache_dir
        )
        embed_times: list[float] = []
        scan_times: list[float] = []
        results: list[dict[str, Any]] = []
        for query in query_set.queries:
            started = time.perf_counter()
            vector = embedder.embed([query.text], query=True)
            embedded = time.perf_counter()
            hits = index.search(vector, k, sources=[query.sources])[0]
            embed_times.append(embedded - started)
            scan_times.append(time.perf_counter() - embedded)
            results.append(
                {
                    "query": query.id,
                    "hits": [
                        _hit_json(index, rank, hit.row, hit.score)
                        for rank, hit in enumerate(hits, start=1)
                    ],
                }
            )
    except (DenseIndexError, ModelError, StoreError) as error:
        out.write(f"error: {error}\n")
        return 1
    manifest = index.manifest
    core: dict[str, object] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "kind": "dense-run",
        "index": {
            "digest": manifest["digest"],
            "model": manifest["model"]["id"],
            "representation": manifest["representation"],
            "count": manifest["count"],
            "sample": manifest["parameters"].get("sample"),
            "corpus": [
                {"source": corpus["source"], "commit": corpus["commit"]}
                for corpus in manifest["corpus"]
            ],
        },
        "parameters": {"k": k},
        "queries": {
            "id": query_set.id,
            "purpose": query_set.purpose,
            "split": query_set.split,
            "digest": query_set.digest,
            "count": len(query_set.queries),
        },
        "results": results,
    }
    totals = [first + second for first, second in zip(embed_times, scan_times, strict=True)]
    latency = _latency(totals)
    report = {
        **core,
        "digest": digest(canonical_json(core)),
        "measurements": measurements(
            open_seconds=round(open_seconds, 3),
            model_load_seconds=round(model_seconds, 3),
            verified=verify,
            latency_ms=latency,
            embed_ms=_latency(embed_times),
            scan_ms=_latency(scan_times),
        ),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    out.write(
        f"Ran {len(query_set.queries)} {query_set.purpose} query(s) against "
        f"{manifest['count']} vectors ({manifest['model']['id']}); wrote "
        f"{out_path.as_posix()}.\n"
        f"Opened in {open_seconds:.2f} s; model loaded in {model_seconds:.2f} s.\n"
    )
    out.write(f"Latency per query: p50 {latency['p50']} ms, p95 {latency['p95']} ms.\n")
    out.write(f"digest {report['digest']}\n")
    return 0
