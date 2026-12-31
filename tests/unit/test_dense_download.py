"""``physrag dense download``: the scheduled rebuild's published index, fetched and checked
(ADR 0005, decision 4; threat model T25)."""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from physrag.api.cli import build_parser, dense_command
from physrag.benchmark.common import canonical_json, digest
from physrag.dense import commands, download
from physrag.dense.download import (
    DownloadError,
    DownloadResult,
    find_hub_index,
    find_release,
    releases_url,
)
from physrag.dense.index import MANIFEST, RECORDS, TEXTS, VECTORS, DenseIndex, DenseIndexError
from physrag.dense.models import MODELS
from physrag.dense.release import ASSETS, package
from physrag.dense.store import PARTIAL, IndexStore
from physrag.registry.loader import load_registry
from support.lookup import World, make_world

REPOSITORY = "Sudo-RR/PhysRAG"
DATASET = "RithwikR/physrag-index"
API = f"https://huggingface.co/api/datasets/{DATASET}"
OLDER = "20261208T041700000000Z"
NEWER = "20261209T041700000000Z"
LATER = "20261210T041700000000Z"
MOMENT = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.UTC)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("download"))


@pytest.fixture(scope="module")
def other(world: World) -> Path:
    """A second index of the same sources, with other vectors and so another digest."""
    return world.build(world.root / "other", max_tokens=8)


class Hub:
    """GitHub's release listing and downloads, from memory."""

    def __init__(self, repository: str = REPOSITORY) -> None:
        self.repository = repository
        self.listing: list[Any] = []
        self.files: dict[str, bytes] = {}
        self.opened: list[str] = []

    def url(self, tag: str, name: str) -> str:
        return f"https://github.com/{self.repository}/releases/download/{tag}/{name}"

    def publish(
        self,
        index: Path,
        name: str,
        *,
        changes: Mapping[str, bytes] | None = None,
        sizes: Mapping[str, int] | None = None,
        **release: Any,
    ) -> str:
        """Publish ``index`` as the newest release, with ``changes`` to its files' bytes
        and ``sizes`` to the sizes the listing gives."""
        tag = str(release.pop("tag", f"index-{name}"))
        assets = []
        for path in sorted(index.iterdir()):
            data = (changes or {}).get(path.name, path.read_bytes())
            self.files[self.url(tag, path.name)] = data
            size = (sizes or {}).get(path.name, len(data))
            url = self.url(tag, path.name)
            assets.append(
                {"name": path.name, "browser_download_url": url, "size": size, "state": "uploaded"}
            )
        entry = {"tag_name": tag, "draft": False, "prerelease": False, "assets": assets}
        self.listing.insert(0, {**entry, **release})
        return tag

    def commit(self, index: Path, name: str, *, title: str | None = None) -> str:
        """Commit ``index`` to the Hugging Face dataset as its newest commit, on ``main``,
        titled ``Index <name>`` unless ``title`` says otherwise."""
        commit = hashlib.sha256(name.encode()).hexdigest()[:40]  # a commit-shaped ID
        tree = []
        for path in sorted(index.iterdir()):
            data = path.read_bytes()
            self.files[
                f"https://huggingface.co/datasets/{DATASET}/resolve/{commit}/{path.name}"
            ] = data
            tree.append({"type": "file", "path": path.name, "size": len(data)})
        tree.append({"type": "file", "path": "README.md", "size": 10})
        tree.append({"type": "directory", "path": "notes", "size": 0})
        for revision in ("main", commit):
            self.files[f"{API}/revision/{revision}"] = json.dumps({"sha": commit}).encode()
        heading = f"Index {name} again, from the release" if title is None else title
        self.files[f"{API}/commits/{commit}?limit=1"] = json.dumps(
            [{"id": commit, "title": heading, "message": ""}]
        ).encode()
        self.files[f"{API}/tree/{commit}"] = json.dumps(tree).encode()
        return commit

    def open(self, url: str) -> io.BytesIO:
        self.opened.append(url)
        if url == releases_url(self.repository):
            return io.BytesIO(json.dumps(self.listing).encode())
        if url not in self.files:
            raise OSError(f"HTTP Error 404: {url}")
        return io.BytesIO(self.files[url])


def never(_: DenseIndex) -> None:
    pass


def fetch(
    store: IndexStore,
    hub: Hub,
    *,
    tag: str | None = None,
    check: Callable[[DenseIndex], None] = never,
    keep: int = 2,
    progress: Callable[[str, int], None] | None = None,
) -> DownloadResult:
    release = find_release(hub.repository, tag=tag, opener=hub.open)
    return download.download(
        store, release, check=check, keep=keep, now=lambda: MOMENT, opener=hub.open,
        progress=progress,
    )  # fmt: skip


def manifest_of(index: Path, *, redigest: bool = True, **changes: Any) -> bytes:
    """The index's manifest with ``changes``; its digest made to match them, or not."""
    document = json.loads((index / MANIFEST).read_text(encoding="utf-8"))
    document.update(changes)
    if redigest:
        core = {k: v for k, v in document.items() if k not in {"digest", "measurements"}}
        document["digest"] = digest(canonical_json(core))
    return json.dumps(document).encode()


def live_store(root: Path, index: Path, name: str = OLDER) -> IndexStore:
    store = IndexStore(root)
    store.root.mkdir()
    shutil.copytree(index, store.root / name)
    store.publish(name)
    return store


def leftovers(store: IndexStore) -> list[str]:
    return sorted(path.name for path in store.root.iterdir() if path.name.endswith(PARTIAL))


def test_the_newest_published_index_goes_live_and_then_is_up_to_date(
    world: World, other: Path, tmp_path: Path
) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    hub.publish(other, NEWER)
    # Drafts, pre-releases, other tags and stray assets are not indexes to take.
    hub.publish(world.index, LATER, draft=True)
    hub.publish(world.index, LATER, tag=f"index-{LATER}x")
    hub.publish(world.index, LATER, tag="v1.0.0")
    hub.publish(world.index, LATER, tag=f"index-{LATER}", prerelease=True)
    newer = next(entry for entry in hub.listing if entry["tag_name"] == f"index-{NEWER}")
    newer["assets"].append({"name": "notes.txt", "state": "uploaded"})
    store = IndexStore(tmp_path / "store")
    told: list[tuple[str, int]] = []

    result = fetch(store, hub, progress=lambda name, size: told.append((name, size)))

    assert (result.status, result.release, result.index) == (
        "downloaded",
        f"index-{NEWER}",
        store.root / NEWER,
    )
    assert store.current() == store.root / NEWER
    live = DenseIndex(store.root / NEWER, verify=True)
    assert result.count == live.manifest["count"]
    assert result.digest == live.manifest["digest"]
    assert result.received == sum(path.stat().st_size for path in other.iterdir())
    assert [name for name, _ in told] == sorted(live.manifest["files"])
    assert leftovers(store) == []
    del live

    hub.opened.clear()
    again = fetch(store, hub)
    assert (again.status, again.index, again.received) == ("current", store.root / NEWER, 0)
    # Only the listing and the manifest are read to tell.
    assert hub.opened == [releases_url(REPOSITORY), hub.url(f"index-{NEWER}", MANIFEST)]


def test_a_packaged_index_downloads_as_it_was_built(world: World, tmp_path: Path) -> None:
    built = live_store(tmp_path / "built", world.index)
    sources = load_registry(world.config).sources
    packed = package(built, sources, tmp_path / "package", check=never)
    hub = Hub()
    hub.publish(packed.path / ASSETS, packed.tag.removeprefix("index-"))
    used = IndexStore(tmp_path / "used")

    result = fetch(used, hub)

    assert (result.status, result.release) == ("downloaded", packed.tag)
    files = sorted(path.name for path in (built.root / OLDER).iterdir())
    assert sorted(path.name for path in result.index.iterdir()) == files
    for name in files:
        assert (result.index / name).read_bytes() == (built.root / OLDER / name).read_bytes()


def test_a_named_release_goes_live_and_old_indexes_are_pruned(
    world: World, other: Path, tmp_path: Path
) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    hub.publish(other, NEWER)
    store = live_store(tmp_path / "store", other, NEWER)

    result = fetch(store, hub, tag=f"index-{OLDER}", keep=1)

    assert (result.status, result.index.name, result.pruned) == ("downloaded", OLDER, (NEWER,))
    pointer = store.pointer()
    assert pointer is not None
    assert pointer.previous == NEWER
    assert not (store.root / NEWER).exists()


def test_a_taken_name_gets_a_new_one(world: World, other: Path, tmp_path: Path) -> None:
    hub = Hub()
    hub.publish(other, NEWER)
    store = live_store(tmp_path / "store", world.index)
    (store.root / NEWER).mkdir()

    result = fetch(store, hub)

    assert result.index.name == "20261209T120000000000Z"
    assert store.current() == result.index


def test_an_unreadable_live_manifest_does_not_count_as_this_index(
    world: World, tmp_path: Path
) -> None:
    hub = Hub()
    hub.publish(world.index, NEWER)
    store = live_store(tmp_path / "store", world.index)
    (store.root / OLDER / MANIFEST).write_text("[]", encoding="utf-8")
    assert fetch(store, hub).status == "downloaded"
    (store.root / NEWER / MANIFEST).write_bytes(b"\xff")
    hub.publish(world.index, LATER)
    assert fetch(store, hub).index.name == LATER


@pytest.mark.parametrize(
    "repository", ["", "owner", "owner/", "/name", "a/b/c", "owner/..", "-owner/name", "o w/n"]
)
def test_a_repository_must_be_owner_slash_name(repository: str) -> None:
    with pytest.raises(DownloadError, match="is not a GitHub repository as OWNER/NAME"):
        releases_url(repository)


def test_no_published_index_is_reported(world: World) -> None:
    hub = Hub()
    with pytest.raises(DownloadError, match=r"has no published release tagged index-<name>"):
        find_release(REPOSITORY, tag=None, opener=hub.open)
    hub.publish(world.index, OLDER)
    with pytest.raises(DownloadError, match=r"has no published release 'index-nope'"):
        find_release(REPOSITORY, tag="index-nope", opener=hub.open)


@pytest.mark.parametrize(
    ("listing", "message"),
    [
        (b"\xff", "the release list is not UTF-8"),
        (b"{", "the release list is not readable"),
        (b"{}", "the release listing is not a list of releases"),
        (b"[1]", "the release listing is not a list of releases"),
        (b'[{"tag_name": "index-20261209T041700000000Z", "draft": false, '
         b'"prerelease": false, "assets": {}}]', "its assets are not a list"),
        (b'[{"tag_name": "index-20261209T041700000000Z", "draft": false, '
         b'"prerelease": false, "assets": [1]}]', "an asset is not a JSON object"),
        (b'[{"tag_name": "index-20261209T041700000000Z", "draft": false, '
         b'"prerelease": false, "assets": [{"name": "manifest.json", "state": "uploaded"}]}]',
         "asset manifest.json has no URL or size"),
        (b'[{"tag_name": "index-20261209T041700000000Z", "draft": false, '
         b'"prerelease": false, "assets": [{"name": "manifest.json", "state": "uploaded", '
         b'"size": true, "browser_download_url": "x"}]}]', "has no URL or size"),
        (b'[{"tag_name": "index-20261209T041700000000Z", "draft": false, '
         b'"prerelease": false, "assets": [{"name": "manifest.json", "state": "uploaded", '
         b'"size": 1, "browser_download_url": "https://example.com/manifest.json"}]}]',
         "asset manifest.json is not served from Sudo-RR/PhysRAG's releases"),
        (b'[{"tag_name": "index-20261209T041700000000Z", "draft": false, '
         b'"prerelease": false, "assets": [{"name": "manifest.json", "state": "uploaded", '
         b'"size": -1, "browser_download_url": "https://github.com/sudo-rr/physrag/releases/'
         b'download/index-20261209T041700000000Z/manifest.json"}]}]', "has a negative size"),
    ],
)  # fmt: skip
def test_a_malformed_listing_is_refused(listing: bytes, message: str) -> None:
    def opener(_: str) -> io.BytesIO:
        return io.BytesIO(listing)

    with pytest.raises(DownloadError, match=message):
        find_release(REPOSITORY, tag=None, opener=opener)


def test_a_listing_past_its_cap_or_out_of_reach_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    monkeypatch.setattr(download, "MAX_LISTING_BYTES", 10)
    with pytest.raises(DownloadError, match="more than 10 bytes"):
        find_release(REPOSITORY, tag=None, opener=hub.open)

    def offline(_: str) -> io.BytesIO:
        raise OSError("Name or service not known")

    with pytest.raises(DownloadError, match="Name or service not known"):
        find_release(REPOSITORY, tag=None, opener=offline)


def test_assets_not_uploaded_are_left_out(world: World, tmp_path: Path) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    for asset in hub.listing[0]["assets"]:
        asset["state"] = "starter"
    with pytest.raises(DownloadError, match=r"the release has no manifest\.json"):
        fetch(IndexStore(tmp_path / "store"), hub)


def _tampered(world: World) -> list[tuple[str, dict[str, Any], str]]:
    vectors = (world.index / VECTORS).read_bytes()
    flipped = vectors[:-1] + bytes([vectors[-1] ^ 1])
    files = json.loads((world.index / MANIFEST).read_text(encoding="utf-8"))["files"]
    return [
        ("a changed file", {"changes": {VECTORS: flipped}},
         "does not match the manifest's SHA-256"),
        ("a longer file", {"changes": {VECTORS: vectors + b"x"}, "sizes": {VECTORS: len(vectors)}},
         "more than the"),
        ("a shorter file", {"changes": {VECTORS: vectors[:-1]}, "sizes": {VECTORS: len(vectors)}},
         "the release lists"),
        ("a longer manifest", {"sizes": {MANIFEST: 10}}, "more than 10 bytes"),
        ("a shorter manifest", {"sizes": {MANIFEST: 10**6}}, "the release lists 1000000"),
        ("a manifest that is not JSON", {"changes": {MANIFEST: b"{"}},
         "the manifest is not readable"),
        ("a manifest that is a list", {"changes": {MANIFEST: b"[]"}}, "is not a JSON object"),
        ("another kind", {"changes": {MANIFEST: b'{"schema_version": 2, "kind": "other"}'}},
         "not a version 2 dense index"),
        ("a stray file name", {"changes": {MANIFEST: manifest_of(
            world.index, files={**files, "../evil.py": files[VECTORS]})}},
         "does not name an index's files"),
        ("a file left out", {"changes": {MANIFEST: manifest_of(
            world.index, files={TEXTS: files[TEXTS]})}}, "does not name an index's files"),
        ("no SHA-256", {"changes": {MANIFEST: manifest_of(
            world.index, files={**files, VECTORS: "md5:00"})}}, "gives no SHA-256 for vectors.npy"),
        ("a stale digest", {"changes": {MANIFEST: manifest_of(
            world.index, redigest=False, count=1)}}, "does not match its own digest"),
    ]  # fmt: skip


def test_tampered_releases_are_refused_and_the_live_index_kept(
    world: World, other: Path, tmp_path: Path
) -> None:
    for number, (case, options, message) in enumerate(_tampered(world)):
        hub = Hub()
        hub.publish(world.index, NEWER, **options)
        store = live_store(tmp_path / f"store-{number}", other)
        with pytest.raises(DownloadError, match=message):
            fetch(store, hub)
        assert store.current() == store.root / OLDER, case
        assert leftovers(store) == [], case
        assert not (store.root / NEWER).exists(), case


def test_a_file_the_release_lacks_is_refused(world: World, tmp_path: Path) -> None:
    hub = Hub()
    hub.publish(world.index, NEWER)
    hub.listing[0]["assets"] = [a for a in hub.listing[0]["assets"] if a["name"] != RECORDS]
    with pytest.raises(DownloadError, match=r"records\.json is missing from the release"):
        fetch(IndexStore(tmp_path / "store"), hub)
    hub.publish(world.index, LATER)
    del hub.files[hub.url(f"index-{LATER}", VECTORS)]
    store = IndexStore(tmp_path / "store")
    with pytest.raises(DownloadError, match="HTTP Error 404"):
        fetch(store, hub)
    assert leftovers(store) == []
    assert store.current() is None


@pytest.mark.parametrize(
    ("cap", "limit", "message"),
    [
        ("MAX_MANIFEST_BYTES", 100, "manifest.json is larger than 100 bytes"),
        ("MAX_FILE_BYTES", 100, "is larger than 100 bytes"),
        ("MAX_INDEX_BYTES", 100, "the index is larger than 100 bytes"),
    ],
)
def test_releases_past_the_size_caps_are_refused(
    world: World,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cap: str,
    limit: int,
    message: str,
) -> None:
    hub = Hub()
    hub.publish(world.index, NEWER)
    if cap == "MAX_INDEX_BYTES":
        monkeypatch.setattr(download, "MAX_FILE_BYTES", limit)
        hub.listing[0]["assets"] = [
            {**asset, "size": 50 if asset["name"] != MANIFEST else asset["size"]}
            for asset in hub.listing[0]["assets"]
        ]
    monkeypatch.setattr(download, cap, limit)
    with pytest.raises(DownloadError, match=message):
        fetch(IndexStore(tmp_path / "store"), hub)
    assert not (tmp_path / "store").exists()


def test_an_index_that_fails_its_check_never_goes_live(
    world: World, other: Path, tmp_path: Path
) -> None:
    hub = Hub()
    hub.publish(world.index, NEWER)
    store = live_store(tmp_path / "store", other)

    def refuse(index: DenseIndex) -> None:
        raise DenseIndexError(f"{index.path.name} does not fit")

    with pytest.raises(DenseIndexError, match=f"{NEWER} does not fit"):
        fetch(store, hub, check=refuse)
    assert store.current() == store.root / OLDER
    assert not (store.root / NEWER).exists()
    assert leftovers(store) == []


class Cli:
    """``physrag dense download`` against a hub, with the world's registry and order."""

    def __init__(self, world: World, hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
        self.world = world
        monkeypatch.setattr(commands, "open_https", hub.open)

    def run(self, store: Path, *extra: str) -> tuple[int, str]:
        argv = ["dense", "download", "--store", str(store), "--config", str(self.world.config)]
        argv += ["--order", str(self.world.order), *extra]
        out = io.StringIO()
        return dense_command(build_parser().parse_args(argv), out), out.getvalue()


def test_the_command_downloads_reports_and_prunes(
    world: World, other: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    cli = Cli(world, hub, monkeypatch)
    monkeypatch.setitem(MODELS, world.model.id, world.model)
    store = tmp_path / "store"

    code, output = cli.run(store)
    assert code == 0, output
    lines = output.splitlines()
    # Nothing is on Hugging Face here, so the GitHub release is read.
    assert lines[0].startswith("Not on Hugging Face (")
    assert lines[0].endswith("); reading GitHub releases.")
    assert lines[1] == (f"Downloading index-{OLDER} from {REPOSITORY} into {store.as_posix()}.")
    assert lines[2].startswith(f"  {RECORDS}: ")
    assert lines[2].endswith(" MB")
    assert lines[-1].startswith(f"Downloaded: {OLDER} is live, with ")

    assert cli.run(store)[1].splitlines()[-1].startswith(f"Up to date: {OLDER} is live")

    hub.publish(other, NEWER)
    code, output = cli.run(store, "--keep", "1")
    assert code == 0
    assert output.splitlines()[-1] == f"Removed {OLDER}."


def test_the_command_refuses_an_index_this_version_cannot_use(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    cli = Cli(world, hub, monkeypatch)
    # The tiny model is not pinned here, so the index's model is unknown.
    code, output = cli.run(tmp_path / "store")
    assert code == 1
    assert output.splitlines()[-1].endswith("was built with a model this version lacks")
    assert IndexStore(tmp_path / "store").current() is None

    code, output = cli.run(tmp_path / "store", "--release", "index-nope")
    assert (code, output) == (
        1,
        f"error: {REPOSITORY} has no published release 'index-nope' holding an index\n",
    )


def test_the_command_reports_a_bad_registry_or_order(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = Cli(world, Hub(), monkeypatch)
    broken = tmp_path / "broken.yaml"
    broken.write_text("schema_version: 99\n", encoding="utf-8")
    code, output = cli.run(tmp_path / "store", "--config", str(broken))
    assert code != 0
    assert broken.as_posix() in output
    code, output = cli.run(tmp_path / "store", "--order", str(broken))
    assert code != 0
    assert broken.as_posix() in output


def test_the_dataset_is_read_at_one_commit_named_by_its_title(world: World, tmp_path: Path) -> None:
    hub = Hub()
    commit = hub.commit(world.index, OLDER)
    release = find_hub_index(DATASET, revision=None, opener=hub.open)
    assert (release.tag, release.commit) == (f"index-{OLDER}", commit)
    # Only index files, each from that one commit; the card and folders are left out.
    assert set(release.assets) == {path.name for path in world.index.iterdir()}
    assert all(f"/resolve/{commit}/" in asset.url for asset in release.assets.values())
    result = download.download(
        IndexStore(tmp_path / "store"), release, check=never, keep=2, now=lambda: MOMENT,
        opener=hub.open,
    )  # fmt: skip
    assert (result.status, result.index.name) == ("downloaded", OLDER)
    assert find_hub_index(DATASET, revision=commit, opener=hub.open).commit == commit


@pytest.mark.parametrize(
    ("dataset", "revision", "message"),
    [
        ("not-a-dataset", None, "is not a Hugging Face dataset as OWNER/NAME"),
        ("a/../b", None, "is not a Hugging Face dataset as OWNER/NAME"),
        (DATASET, "../main", "is not a revision"),
        (DATASET, "nope", "HTTP Error 404"),
    ],
)
def test_a_bad_dataset_or_revision_is_refused(
    dataset: str, revision: str | None, message: str
) -> None:
    hub = Hub()
    with pytest.raises(DownloadError, match=message.replace("(", r"\(")):
        find_hub_index(dataset, revision=revision, opener=hub.open)


@pytest.mark.parametrize(
    "title", ["Upload folder", "Index", "Index ../x", "index 20261209T041700123456Z"]
)
def test_a_commit_whose_title_names_no_index_is_refused(world: World, title: str) -> None:
    hub = Hub()
    commit = hub.commit(world.index, OLDER, title=title)
    with pytest.raises(DownloadError, match=f"commit {commit[:12]} names no index in its title"):
        find_hub_index(DATASET, revision=None, opener=hub.open)


def test_the_command_reads_hugging_face_first_and_never_falls_back_from_a_revision(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Hub()
    hub.publish(world.index, OLDER)
    commit = hub.commit(world.index, NEWER)
    cli = Cli(world, hub, monkeypatch)
    monkeypatch.setitem(MODELS, world.model.id, world.model)
    store = tmp_path / "store"

    code, output = cli.run(store)
    assert code == 0, output
    assert output.splitlines()[0] == (
        f"Downloading index-{NEWER} from {DATASET} at {commit} into {store.as_posix()}."
    )
    assert not [url for url in hub.opened if url.startswith("https://api.github.com")]

    # A revision asked for and not found is an error, not a quiet fall back to GitHub.
    hub.opened.clear()
    code, output = cli.run(tmp_path / "other", "--revision", "nope")
    assert code == 1
    assert output.startswith("error: ")
    assert not [url for url in hub.opened if url.startswith("https://api.github.com")]

    # '' reads only GitHub releases.
    code, output = cli.run(tmp_path / "third", "--dataset", "")
    assert code == 0, output
    assert output.splitlines()[0].startswith(f"Downloading index-{OLDER} from {REPOSITORY} ")
