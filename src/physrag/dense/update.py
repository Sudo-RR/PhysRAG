"""Keep a store's live index current (ADR 0005, decision 4).

1. **Check.** Resolve each source's tracked ref, or a pinned commit, to a commit.
2. **Rebuild,** only if a commit, the sources, their roots or exclusions, the model, the
   extraction or the token limit differ from the live index's, or it lacks the texts
   re-ranking reads. Declarations are read again from source text, and only texts the
   live index lacks are embedded; the rest are copied from it.
3. **Publish.** The new index is written beside the live one, opened with every digest
   checked, given to ``check``, and only then made live. The previous index is kept.

With batches of one text, the default, each text's vector does not depend on the others,
so an updated index holds the same files as a clean build at the same commits.
"""

from __future__ import annotations

import datetime
import shutil
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from physrag.dense.embed import Embedder
from physrag.dense.index import DenseIndex, Large, build, reusable
from physrag.dense.records import EXTRACTION
from physrag.dense.store import IndexStore
from physrag.registry.models import Source
from physrag.resolve.git import RemoteCache

type Status = Literal["current", "updated"]


@dataclass(frozen=True, slots=True)
class UpdateResult:
    status: Status
    index: Path
    commits: dict[str, str]
    """Each source's commit in the live index after the update."""
    before: dict[str, str]
    """Each source's commit in the live index before it; empty if there was none."""
    count: int
    embedded: int
    reused: int
    pruned: tuple[str, ...]
    seconds: float

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "index": self.index.name,
            "commits": self.commits,
            "before": self.before,
            "count": self.count,
            "embedded": self.embedded,
            "reused": self.reused,
            "pruned": list(self.pruned),
            "seconds": round(self.seconds, 3),
        }


type CorpusKey = tuple[str, str, str, list[str], list[str]]


def _corpus_key(manifest: Mapping[str, Any]) -> list[CorpusKey]:
    """Each source's identity, commit, roots and exclusions; an index built before sources
    could exclude modules has no ``exclude`` entries and excluded nothing."""
    return [
        (
            corpus["source"],
            corpus["url"],
            corpus["commit"],
            list(corpus["roots"]),
            list(corpus.get("exclude", [])),
        )
        for corpus in manifest["corpus"]
    ]


def is_current(
    live: DenseIndex, embedder: Embedder, sources: Sequence[Source], commits: Mapping[str, str]
) -> bool:
    """Whether the live index is what a build would make now: same model, representation,
    extraction and token limit, the whole of each source, the same sources, roots,
    exclusions and commits, and the declarations' texts. An index from before extractions
    were recorded is extraction 1."""
    wanted: list[CorpusKey] = [
        (
            source.id,
            source.url,
            commits[source.id],
            [root.module for root in source.roots],
            list(source.exclude),
        )
        for source in sources
    ]
    return (
        reusable(live, embedder)
        and live.manifest.get("extraction") == EXTRACTION
        and live.manifest["parameters"]["sample"] is None
        and live.has_texts
        and _corpus_key(live.manifest) == wanted
    )


def update(
    store: IndexStore,
    embedder: Embedder,
    sources: Sequence[Source],
    cache: RemoteCache,
    *,
    pins: Mapping[str, str],
    keep: int,
    check: Callable[[DenseIndex], None],
    now: Callable[[], datetime.datetime],
    progress: Callable[[int, int], None] | None = None,
    large: Large | None = None,
) -> UpdateResult:
    """Bring the store's live index up to date with the sources, as the module describes.
    ``pins`` reads some sources at a fixed commit instead of their tracked ref. ``check``
    raises to refuse a new index before it goes live. With ``large``, an index without the
    larger model's vectors, or with another model's or descriptions, is not current."""
    started = time.perf_counter()
    with store.locked():
        commits = {
            source.id: cache.repository(source.url).resolve_ref(pins.get(source.id, source.ref))
            for source in sources
        }
        live_path = store.current()
        live = None if live_path is None else DenseIndex(live_path, verify=True)
        held = [] if live is None else _corpus_key(live.manifest)
        before = {source_id: commit for source_id, _, commit, _, _ in held}
        wide_current = large is None or (
            live is not None
            and live.large is not None
            and live.manifest.get("large") == large.spec()
        )
        if live is not None and wide_current and is_current(live, embedder, sources, commits):
            return UpdateResult(
                "current",
                live.path,
                commits,
                before,
                int(live.manifest["count"]),
                0,
                0,
                (),
                time.perf_counter() - started,
            )
        name = store.new_name(now())
        path = store.root / name
        manifest = build(
            embedder,
            sources,
            cache,
            path,
            commits=commits,
            progress=progress,
            previous=live,
            large=large,
        )
        # An index's files stay memory-mapped while it is open, and Windows cannot delete
        # a mapped file: let go of each index before its directory may be removed.
        del live
        candidate = DenseIndex(path, verify=True)
        try:
            check(candidate)
        except BaseException as error:
            del candidate
            traceback.clear_frames(error.__traceback__)
            shutil.rmtree(path, ignore_errors=True)
            raise
        del candidate
        store.publish(name)
        pruned = store.prune(keep=keep)
    taken = manifest["measurements"]
    return UpdateResult(
        "updated",
        path,
        commits,
        before,
        int(manifest["count"]),
        int(taken["embedded"]),
        int(taken["reused"]),
        tuple(pruned),
        time.perf_counter() - started,
    )
