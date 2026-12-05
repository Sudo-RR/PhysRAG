from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path

import pytest

from physrag.dense.store import (
    LOCK,
    NAME,
    POINTER,
    IndexStore,
    Pointer,
    StoreError,
    live_index,
)

FIRST = "20261205T193000000001Z"
SECOND = "20261206T041700000002Z"
THIRD = "20261207T041700000003Z"


def store_with(tmp_path: Path, *names: str) -> IndexStore:
    store = IndexStore(tmp_path / "store")
    for name in names:
        (store.root / name).mkdir(parents=True)
        (store.root / name / "manifest.json").write_text("{}", encoding="utf-8")
    return store


def test_a_store_without_a_pointer_has_no_live_index(tmp_path: Path) -> None:
    store = store_with(tmp_path, FIRST)
    assert store.pointer() is None
    assert store.current() is None
    # A plain index directory is read as itself.
    assert live_index(store.root) == store.root


def test_publishing_switches_the_live_index_and_keeps_the_previous(tmp_path: Path) -> None:
    store = store_with(tmp_path, FIRST, SECOND)
    assert store.publish(FIRST) == Pointer(FIRST, None)
    assert store.current() == store.root / FIRST
    assert store.publish(SECOND) == Pointer(SECOND, FIRST)
    assert live_index(store.root) == store.root / SECOND
    document = json.loads((store.root / POINTER).read_text(encoding="utf-8"))
    assert document == {"schema_version": 1, "current": SECOND, "previous": FIRST}
    # The pointer is replaced whole; nothing is left staged beside it.
    assert sorted(path.name for path in store.root.iterdir()) == [FIRST, SECOND, POINTER]


@pytest.mark.parametrize("name", ["missing", "20261205T193000000009Z", "../outside", ""])
def test_only_an_index_in_the_store_can_be_published(tmp_path: Path, name: str) -> None:
    store = store_with(tmp_path, FIRST)
    (tmp_path / "outside").mkdir()
    with pytest.raises(StoreError, match="is not an index in"):
        store.publish(name)
    assert store.pointer() is None


def test_rolling_back_swaps_the_live_and_previous_indexes(tmp_path: Path) -> None:
    store = store_with(tmp_path, FIRST, SECOND)
    with pytest.raises(StoreError, match="no previous index to switch back to"):
        store.roll_back()
    store.publish(FIRST)
    with pytest.raises(StoreError, match="no previous index to switch back to"):
        store.roll_back()
    store.publish(SECOND)
    assert store.roll_back() == Pointer(FIRST, SECOND)
    assert store.roll_back() == Pointer(SECOND, FIRST)
    (store.root / FIRST / "manifest.json").unlink()
    (store.root / FIRST).rmdir()
    with pytest.raises(StoreError, match=f"the previous index {FIRST} is gone"):
        store.roll_back()
    assert store.pointer() == Pointer(SECOND, FIRST)


def test_pruning_keeps_the_live_index_and_with_two_the_previous(tmp_path: Path) -> None:
    store = store_with(tmp_path, FIRST, SECOND, THIRD, THIRD.replace("3Z", "4Z") + ".partial")
    (store.root / "notes").mkdir()
    (store.root / "20261205T19300000000Z").mkdir()  # one digit short: not a name we give
    (store.root / "20261208T041700000005Z").write_text("a file, not an index", encoding="utf-8")
    store.publish(SECOND)
    store.publish(THIRD)
    assert store.prune(keep=2) == [FIRST, "20261207T041700000004Z.partial"]
    assert store.prune(keep=2) == []
    assert store.prune(keep=1) == [SECOND]
    assert sorted(path.name for path in store.root.iterdir()) == [
        "20261205T19300000000Z",
        THIRD,
        "20261208T041700000005Z",
        POINTER,
        "notes",
    ]
    with pytest.raises(StoreError, match="keep at least the live index"):
        store.prune(keep=0)


def test_pruning_a_store_with_no_live_index_removes_every_index(tmp_path: Path) -> None:
    store = store_with(tmp_path, FIRST, SECOND + ".partial")
    assert store.prune(keep=2) == [FIRST, SECOND + ".partial"]


def test_an_index_that_cannot_be_deleted_yet_is_left_for_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = store_with(tmp_path, FIRST, SECOND, THIRD)
    store.publish(THIRD)
    delete = shutil.rmtree

    def busy(path: Path) -> None:
        if path.name == FIRST:
            raise PermissionError("the file is in use by another process")
        delete(path)

    monkeypatch.setattr(shutil, "rmtree", busy)
    assert store.prune(keep=1) == [SECOND]
    monkeypatch.undo()
    assert store.prune(keep=1) == [FIRST]


def test_pruning_does_not_follow_links(tmp_path: Path) -> None:
    store = store_with(tmp_path, FIRST)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_text("not the store's", encoding="utf-8")
    try:
        (store.root / SECOND).symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this system does not let the tests make symbolic links")
    store.publish(FIRST)
    assert store.prune(keep=1) == []
    assert (outside / "kept").exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "is not readable"),
        ("[]", "not a version 1 pointer"),
        ('{"schema_version": 2, "current": "x", "previous": null}', "not a version 1 pointer"),
        ('{"schema_version": 1, "previous": null}', "'current'"),
        ('{"schema_version": 1, "current": "../x", "previous": null}', "is not an index name"),
        (f'{{"schema_version": 1, "current": "{FIRST}", "previous": 3}}', "is not an index name"),
        (f'{{"schema_version": 1, "current": "{FIRST}", "x": "{"y" * 5000}"}}', "is not readable"),
    ],
)
def test_a_damaged_pointer_is_refused(tmp_path: Path, text: str, message: str) -> None:
    store = store_with(tmp_path, FIRST)
    (store.root / POINTER).write_text(text, encoding="utf-8")
    with pytest.raises(StoreError, match=message):
        store.pointer()
    with pytest.raises(StoreError, match=message):
        live_index(store.root)


def test_new_names_are_utc_moments_no_directory_has(tmp_path: Path) -> None:
    store = store_with(tmp_path)
    store.root.mkdir()
    zone = datetime.timezone(datetime.timedelta(hours=2))
    moment = datetime.datetime(2026, 12, 5, 21, 30, 0, 1, tzinfo=zone)
    name = store.new_name(moment)
    assert name == FIRST
    assert NAME.fullmatch(name)
    (store.root / FIRST).mkdir()
    (store.root / "20261205T193000000002Z.partial").mkdir()
    assert store.new_name(moment) == "20261205T193000000003Z"


def test_one_update_holds_the_lock_at_a_time(tmp_path: Path) -> None:
    store = IndexStore(tmp_path / "new" / "store")
    with store.locked():
        assert (store.root / LOCK).exists()
        with pytest.raises(StoreError, match="another update is running, or one was killed"):
            store.locked().__enter__()
        assert (store.root / LOCK).exists()
    assert not (store.root / LOCK).exists()
    with pytest.raises(RuntimeError, match="stopped"), store.locked():
        raise RuntimeError("stopped")
    assert not (store.root / LOCK).exists()
