"""Fetch the lookup's index from the Hugging Face dataset the rebuild publishes to (ADR 0009),
or from a release of the PhysRAG repository (ADR 0005, decision 4).

:func:`find_hub_index` reads the dataset at a revision, ``main`` by default, resolved to a full
commit SHA whose ``index-<name>`` tag names the index; its files are fetched from that commit.

The scheduled rebuild publishes each new index as a GitHub release tagged ``index-<name>``,
``<name>`` being the index's name in the rebuild's store. The release's assets are the
index's files, ``manifest.json`` among them. :func:`find_release` picks the newest such
release, or a named one, and :func:`download`:

1. reads the manifest under a size cap and checks it: its kind and version, its own
   digest, and file names drawn only from the files an index has;
2. stops if the store's live index has that manifest's digest: "Up to date";
3. otherwise fetches each file the manifest names, over HTTPS, into a new directory of the
   store, refusing it as soon as it grows past the size the release gives, and checks its
   SHA-256 against the manifest;
4. opens the new index with every digest checked, gives it to ``check``, and only then
   makes it live, keeping the previous one, as ``physrag dense update`` does.

What is fetched is data: JSON parsed under size caps, NumPy arrays loaded without pickle.
Nothing from the release runs. HTTPS, and the dataset's commit or the repository's own
releases, are what make it the index the rebuild published (threat model T25).
"""

from __future__ import annotations

import datetime
import hashlib
import re
import shutil
import time
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from physrag.benchmark.common import canonical_json, digest
from physrag.dense.index import (
    DIGESTS,
    LARGE,
    LARGE_DIGESTS,
    MANIFEST,
    OFFSETS,
    RECORDS,
    SCHEMA_VERSION,
    TEXTS,
    USES,
    VECTORS,
    DenseIndex,
)
from physrag.dense.models import ModelError, Opener
from physrag.dense.store import NAME, PARTIAL, IndexStore
from physrag.documents import DocumentInvalid, parse_json, read_text

API: Final = "https://api.github.com"
HUB: Final = "https://huggingface.co"
TAG_PREFIX: Final = "index-"
INDEX_FILES: Final = frozenset(
    {RECORDS, VECTORS, DIGESTS, TEXTS, OFFSETS, USES, LARGE, LARGE_DIGESTS}
)
"""The only files a release may make the store write, besides the manifest."""
REQUIRED_FILES: Final = frozenset({RECORDS, VECTORS, DIGESTS})
MAX_LISTING_BYTES: Final = 8 * 1024 * 1024
MAX_MANIFEST_BYTES: Final = 16 * 1024 * 1024
MAX_FILE_BYTES: Final = 2 * 1024 * 1024 * 1024
"""GitHub's own limit on a release asset."""
MAX_INDEX_BYTES: Final = 4 * 1024 * 1024 * 1024
_REPOSITORY: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
_SHA256: Final = re.compile(r"sha256:[0-9a-f]{64}")
_COMMIT: Final = re.compile(r"[0-9a-f]{40}")
_REVISION: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_CHUNK: Final = 1024 * 1024


class DownloadError(Exception):
    """The release cannot be found, or what it holds is not an index to keep."""


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    url: str
    size: int


@dataclass(frozen=True, slots=True)
class Release:
    """A published index: its tag and the assets it holds, by name."""

    tag: str
    assets: Mapping[str, Asset]
    commit: str | None = None
    """The Hugging Face dataset commit it was read from; None for a GitHub release."""

    @property
    def name(self) -> str:
        """The index's name in the store it was published from."""
        return self.tag.removeprefix(TAG_PREFIX)


@dataclass(frozen=True, slots=True)
class DownloadResult:
    status: str
    """``"current"`` when the live index was already this one, else ``"downloaded"``."""
    release: str
    index: Path
    count: int
    digest: str
    received: int
    pruned: tuple[str, ...]
    seconds: float


def releases_url(repository: str) -> str:
    """The API URL listing the repository's releases, newest first."""
    if not _REPOSITORY.fullmatch(repository) or ".." in repository:
        raise DownloadError(f"{repository[:100]!r} is not a GitHub repository as OWNER/NAME")
    return f"{API}/repos/{repository}/releases?per_page=100"


def _read(opener: Opener, url: str, limit: int) -> bytes:
    data = bytearray()
    try:
        with opener(url) as response:
            while chunk := response.read(_CHUNK):
                data += chunk
                if len(data) > limit:
                    raise DownloadError(f"{url}: more than {limit} bytes")
    except (OSError, ModelError) as error:
        raise DownloadError(f"{url}: {error}") from None
    return bytes(data)


def _json(data: bytes, what: str) -> object:
    try:
        return parse_json(data.decode("utf-8"), what)
    except UnicodeDecodeError:
        raise DownloadError(f"the {what} is not UTF-8") from None
    except DocumentInvalid as invalid:
        problems = "; ".join(problem.message for problem in invalid.problems)
        raise DownloadError(f"the {what} is not readable: {problems}") from None


def _release(entry: object, repository: str) -> Release | None:
    """The published index of one entry of the listing, or None for any other release."""
    if not isinstance(entry, dict):
        raise DownloadError("the release listing is not a list of releases")
    tag = entry.get("tag_name")
    if not isinstance(tag, str) or not tag.startswith(TAG_PREFIX):
        return None
    if entry.get("draft") is not False or entry.get("prerelease") is not False:
        return None
    if NAME.fullmatch(tag.removeprefix(TAG_PREFIX)) is None:
        return None
    raw = entry.get("assets")
    if not isinstance(raw, list):
        raise DownloadError(f"release {tag}: its assets are not a list")
    served = f"https://github.com/{repository}/releases/download/{tag}/".lower()
    assets: dict[str, Asset] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise DownloadError(f"release {tag}: an asset is not a JSON object")
        name, url, size = item.get("name"), item.get("browser_download_url"), item.get("size")
        if not isinstance(name, str) or name not in INDEX_FILES | {MANIFEST}:
            continue
        if item.get("state") != "uploaded":
            continue
        if not isinstance(url, str) or not isinstance(size, int) or isinstance(size, bool):
            raise DownloadError(f"release {tag}: asset {name} has no URL or size")
        if url.lower() != served + name.lower():
            raise DownloadError(
                f"release {tag}: asset {name} is not served from {repository}'s releases"
            )
        if size < 0:
            raise DownloadError(f"release {tag}: asset {name} has a negative size")
        assets[name] = Asset(name, url, size)
    return Release(tag, assets)


def find_release(repository: str, *, tag: str | None, opener: Opener) -> Release:
    """The newest published index of ``repository``, or the one tagged ``tag``. Index
    names are times, so the newest is the greatest tag."""
    listing = _json(_read(opener, releases_url(repository), MAX_LISTING_BYTES), "release list")
    if not isinstance(listing, list):
        raise DownloadError("the release listing is not a list of releases")
    found = [found for entry in listing if (found := _release(entry, repository)) is not None]
    if tag is not None:
        found = [release for release in found if release.tag == tag]
    if not found:
        wanted = f"release {tag[:100]!r}" if tag else f"release tagged {TAG_PREFIX}<name>"
        raise DownloadError(f"{repository} has no published {wanted} holding an index")
    return max(found, key=lambda release: release.tag)


def _tagged(refs: object, commit: str, dataset: str) -> str:
    """The commit's ``index-<name>`` tag; the greatest if it has several."""
    tags = refs.get("tags") if isinstance(refs, dict) else None
    if not isinstance(tags, list):
        raise DownloadError(f"{dataset}: its refs are not readable")
    names = [
        name
        for tag in tags
        if isinstance(tag, dict)
        and tag.get("targetCommit") == commit
        and isinstance(name := tag.get("name"), str)
        and name.startswith(TAG_PREFIX)
        and NAME.fullmatch(name.removeprefix(TAG_PREFIX)) is not None
    ]
    if not names:
        raise DownloadError(f"{dataset}: commit {commit[:12]} has no {TAG_PREFIX}<name> tag")
    return max(names)


def find_hub_index(dataset: str, *, revision: str | None, opener: Opener) -> Release:
    """The index in the Hugging Face dataset ``dataset`` at ``revision`` (a branch, tag or
    full commit SHA; ``main`` if None), its files served from that one commit."""
    if not _REPOSITORY.fullmatch(dataset) or ".." in dataset:
        raise DownloadError(f"{dataset[:100]!r} is not a Hugging Face dataset as OWNER/NAME")
    wanted = revision or "main"
    if not _REVISION.fullmatch(wanted) or ".." in wanted:
        raise DownloadError(f"{wanted[:100]!r} is not a revision")
    api = f"{HUB}/api/datasets/{dataset}"
    info = _json(_read(opener, f"{api}/revision/{wanted}", MAX_LISTING_BYTES), "dataset revision")
    commit = info.get("sha") if isinstance(info, dict) else None
    if not isinstance(commit, str) or _COMMIT.fullmatch(commit) is None:
        raise DownloadError(f"{dataset}: revision {wanted!r} has no commit")
    tag = _tagged(
        _json(_read(opener, f"{api}/refs", MAX_LISTING_BYTES), "dataset refs"), commit, dataset
    )
    tree = _json(_read(opener, f"{api}/tree/{commit}", MAX_LISTING_BYTES), "dataset files")
    if not isinstance(tree, list):
        raise DownloadError(f"{dataset}: its files are not a list")
    assets: dict[str, Asset] = {}
    for item in tree:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        path, size = item.get("path"), item.get("size")
        if not isinstance(path, str) or path not in INDEX_FILES | {MANIFEST}:
            continue
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise DownloadError(f"{dataset}: {path} has no size")
        assets[path] = Asset(path, f"{HUB}/datasets/{dataset}/resolve/{commit}/{path}", size)
    return Release(tag, assets, commit)


def _manifest(document: object, release: Release) -> dict[str, Any]:
    """The release's manifest, once it is a dense index this version reads, names only
    files an index has, each in the release, and matches its own digest."""
    if not isinstance(document, dict):
        raise DownloadError(f"{release.tag}: the manifest is not a JSON object")
    if document.get("schema_version") != SCHEMA_VERSION or document.get("kind") != "dense-index":
        raise DownloadError(
            f"{release.tag}: not a version {SCHEMA_VERSION} dense index, which this version reads"
        )
    files = document.get("files")
    if not isinstance(files, dict) or not REQUIRED_FILES <= files.keys() <= INDEX_FILES:
        raise DownloadError(f"{release.tag}: the manifest does not name an index's files")
    for name, value in files.items():
        if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
            raise DownloadError(f"{release.tag}: the manifest gives no SHA-256 for {name}")
        if name not in release.assets:
            raise DownloadError(f"{release.tag}: {name} is missing from the release")
    core = {key: value for key, value in document.items() if key not in {"digest", "measurements"}}
    if document.get("digest") != digest(canonical_json(core)):
        raise DownloadError(f"{release.tag}: the manifest does not match its own digest")
    return document


def _live(store: IndexStore) -> tuple[Path, object] | None:
    """The live index and its manifest's digest, or None if the store has no live index.
    The digest is None if the manifest cannot be read."""
    live = store.current()
    if live is None:
        return None
    try:
        document = parse_json(read_text(live / MANIFEST, MAX_MANIFEST_BYTES), "manifest")
    except DocumentInvalid:
        return live, None
    return live, document.get("digest") if isinstance(document, dict) else None


def _fetch(opener: Opener, asset: Asset, expected: str, target: Path) -> int:
    hasher = hashlib.sha256()
    received = 0
    try:
        with opener(asset.url) as response, target.open("wb") as handle:
            while chunk := response.read(_CHUNK):
                received += len(chunk)
                if received > asset.size:
                    raise DownloadError(f"{asset.url}: more than the {asset.size} bytes listed")
                hasher.update(chunk)
                handle.write(chunk)
    except (OSError, ModelError) as error:
        raise DownloadError(f"{asset.url}: {error}") from None
    if received != asset.size:
        raise DownloadError(f"{asset.url}: {received} bytes; the release lists {asset.size}")
    if "sha256:" + hasher.hexdigest() != expected:
        raise DownloadError(f"{asset.url} does not match the manifest's SHA-256")
    return received


def _checked_count(path: Path, check: Callable[[DenseIndex], None]) -> int:
    index = DenseIndex(path, verify=True)
    check(index)
    return int(index.manifest["count"])


def download(
    store: IndexStore,
    release: Release,
    *,
    check: Callable[[DenseIndex], None],
    keep: int,
    now: Callable[[], datetime.datetime],
    opener: Opener,
    progress: Callable[[str, int], None] | None = None,
) -> DownloadResult:
    """Make the release's index the store's live index, as the module describes. ``check``
    raises to refuse it before it goes live; ``progress`` is told each file and its size
    once the file is in and checked."""
    started = time.perf_counter()
    listed = release.assets.get(MANIFEST)
    if listed is None:
        raise DownloadError(f"{release.tag}: the release has no {MANIFEST}")
    if listed.size > MAX_MANIFEST_BYTES:
        raise DownloadError(f"{release.tag}: {MANIFEST} is larger than {MAX_MANIFEST_BYTES} bytes")
    raw = _read(opener, listed.url, listed.size)
    if len(raw) != listed.size:
        raise DownloadError(f"{listed.url}: {len(raw)} bytes; the release lists {listed.size}")
    manifest = _manifest(_json(raw, "manifest"), release)
    files: dict[str, str] = manifest["files"]
    sizes = {name: release.assets[name].size for name in files}
    for name, size in sizes.items():
        if size > MAX_FILE_BYTES:
            raise DownloadError(f"{release.tag}: {name} is larger than {MAX_FILE_BYTES} bytes")
    if sum(sizes.values()) > MAX_INDEX_BYTES:
        raise DownloadError(f"{release.tag}: the index is larger than {MAX_INDEX_BYTES} bytes")
    with store.locked():
        live = _live(store)
        if live is not None and live[1] == manifest["digest"]:
            return DownloadResult(
                "current",
                release.tag,
                live[0],
                int(manifest["count"]),
                str(manifest["digest"]),
                0,
                (),
                time.perf_counter() - started,
            )
        name = release.name
        if (store.root / name).exists() or (store.root / (name + PARTIAL)).exists():
            name = store.new_name(now())
        partial, path = store.root / (name + PARTIAL), store.root / name
        received = len(raw)
        try:
            partial.mkdir()
            (partial / MANIFEST).write_bytes(raw)
            for file_name in sorted(files):
                asset = release.assets[file_name]
                received += _fetch(opener, asset, files[file_name], partial / file_name)
                if progress:
                    progress(file_name, asset.size)
            partial.rename(path)
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
        try:
            count = _checked_count(path, check)
        except BaseException as error:
            # Let go of the index's memory maps before deleting it, as Windows requires.
            traceback.clear_frames(error.__traceback__)
            shutil.rmtree(path, ignore_errors=True)
            raise
        store.publish(name)
        pruned = store.prune(keep=keep)
    return DownloadResult(
        "downloaded",
        release.tag,
        path,
        count,
        str(manifest["digest"]),
        received,
        tuple(pruned),
        time.perf_counter() - started,
    )
