"""The files the scheduled rebuild publishes as a GitHub release (ADR 0005, decision 4).

``physrag dense package`` writes them to a new directory, for the rebuild's publish job::

    DIR/tag         index-NAME, the release's tag, for the store's live index NAME
    DIR/notes.md    the release notes: rows, model, digest, and each source's commit and licence
    DIR/assets/     manifest.json and the index files it names

Before anything is written, the live index is opened with every digest checked and passed
to ``check``, and each of its sources must be in the registry, which gives its licence: an
index whose texts come from a source with no known licence is not packaged (SPECIFICATION
§9.3). The publish job runs no PhysRAG code: it reads ``tag`` and uploads ``assets``
(threat model T15).
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from physrag.dense.download import TAG_PREFIX
from physrag.dense.index import MANIFEST, DenseIndex
from physrag.dense.store import IndexStore
from physrag.registry.models import Source

ASSETS: Final = "assets"
NOTES: Final = "notes.md"
TAG: Final = "tag"

_COMMIT = re.compile(r"[0-9a-f]{40}")


class PackageError(Exception):
    """The live index cannot be packaged for a release."""


@dataclass(frozen=True)
class Package:
    """A packaged index: its release ``tag``, row ``count`` and the ``size`` of its assets."""

    tag: str
    path: Path
    count: int
    size: int


def package(
    store: IndexStore,
    registered: Sequence[Source],
    out: Path,
    *,
    check: Callable[[DenseIndex], None],
) -> Package:
    """Write the store's live index, its tag and its release notes to ``out``, which must
    not exist yet."""
    live = store.current()
    if live is None:
        raise PackageError(f"{store.root.as_posix()} has no live index")
    index = DenseIndex(live, verify=True)
    check(index)
    manifest = index.manifest
    sources = _sources(manifest, registered)
    try:
        out.mkdir(parents=True)
    except FileExistsError:
        raise PackageError(f"{out.as_posix()} already exists") from None
    assets = out / ASSETS
    assets.mkdir()
    for name in (MANIFEST, *sorted(manifest["files"])):
        shutil.copyfile(live / name, assets / name)
    tag = f"{TAG_PREFIX}{live.name}"
    with (out / TAG).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{tag}\n")
    with (out / NOTES).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(notes(tag, manifest, sources))
    size = sum(path.stat().st_size for path in assets.iterdir())
    return Package(tag=tag, path=out, count=int(manifest["count"]), size=size)


def _sources(manifest: dict[str, Any], registered: Sequence[Source]) -> list[tuple[Source, str]]:
    """Each source of the index, from the registry, with the commit it was read at."""
    known = {source.id: source for source in registered}
    found = []
    for corpus in manifest["corpus"]:
        source = known.get(corpus["source"])
        if source is None:
            raise PackageError(
                f"the index's source {corpus['source']!r} is not in the registry, "
                "so the licence of its texts is not known"
            )
        commit = corpus["commit"]
        if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
            raise PackageError(f"the index gives no full commit for {source.id}")
        found.append((source, commit))
    return found


def notes(tag: str, manifest: dict[str, Any], sources: Sequence[tuple[Source, str]]) -> str:
    """The release notes: what the index holds, and where its texts come from."""
    name = tag.removeprefix(TAG_PREFIX)
    lines = [
        f"The lookup's index `{name}`, made by the scheduled rebuild: "
        f"{int(manifest['count']):,} rows, embedded with `{manifest['model']['id']}`.",
        "",
        "| Source | Repository | Commit | Licence |",
        "| --- | --- | --- | --- |",
        *(
            f"| {source.id} | {source.url} | `{commit}` | {source.licence.spdx} |"
            for source, commit in sources
        ),
        "",
        "The declaration texts in `texts.bin` and `records.json` come from these sources, at "
        "these commits, under their licences.",
        "",
        "To make it a store's live index:",
        "",
        "```bash",
        f"uv run physrag dense download --store runs/lookup --release {tag}",
        "```",
        "",
        "The download checks every file against `manifest.json`, whose digest is "
        f"`{manifest['digest']}`.",
        "",
    ]
    return "\n".join(lines)
