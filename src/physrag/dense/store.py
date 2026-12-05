"""A directory of dense indexes, one of them live (ADR 0005, decision 4).

A store holds index directories, each named for the moment it was made, and
``current.json``, which names the live index and the one before it::

    store/
      current.json          {"schema_version": 1, "current": NAME, "previous": NAME}
      update.lock           while an update runs
      20261205T193000123456Z/
      20261206T041700654321Z/

An update writes a new index beside the live one, checks it, and then replaces
``current.json`` in one step: :func:`os.replace` is atomic on POSIX and on Windows. A
reader sees the old index or the new one, never a mix, and an update that stops early
leaves the live index as it was. The previous index is kept, to switch back to.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from physrag.documents import DocumentInvalid, parse_json, read_text

POINTER: Final = "current.json"
LOCK: Final = "update.lock"
SCHEMA_VERSION: Final = 1
NAME: Final = re.compile(r"[0-9]{8}T[0-9]{12}Z")
PARTIAL: Final = ".partial"
_MAX_POINTER_BYTES: Final = 4096


class StoreError(Exception):
    """The store cannot be read or changed as asked."""


@dataclass(frozen=True, slots=True)
class Pointer:
    current: str
    previous: str | None


def live_index(path: Path) -> Path:
    """The live index of the store at ``path``, or ``path`` itself if it is not a store."""
    pointer = IndexStore(path).pointer()
    return path if pointer is None else path / pointer.current


def _name(value: object) -> str:
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError(f"{value!r} is not an index name")
    return value


class IndexStore:
    """The indexes under ``root``."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def pointer(self) -> Pointer | None:
        """The live index and the one before it, or None for a store with no index yet."""
        path = self.root / POINTER
        if not path.exists():
            return None
        try:
            document = parse_json(read_text(path, _MAX_POINTER_BYTES, POINTER), POINTER)
            if not isinstance(document, dict) or document.get("schema_version") != (SCHEMA_VERSION):
                raise ValueError(f"not a version {SCHEMA_VERSION} pointer")
            previous = document["previous"]
            return Pointer(
                _name(document["current"]), None if previous is None else _name(previous)
            )
        except DocumentInvalid as invalid:
            problems = "; ".join(problem.message for problem in invalid.problems)
            raise StoreError(f"{path.as_posix()} is not readable: {problems}") from invalid
        except (KeyError, ValueError) as error:
            raise StoreError(f"{path.as_posix()} is not readable: {error}") from error

    def current(self) -> Path | None:
        """The live index's directory, or None for a store with no index yet."""
        pointer = self.pointer()
        return None if pointer is None else self.root / pointer.current

    def new_name(self, now: datetime.datetime) -> str:
        """A name for a new index, made at ``now`` (UTC), that no directory here has."""
        moment = now.astimezone(datetime.UTC)
        while True:
            name = moment.strftime("%Y%m%dT%H%M%S%fZ")
            if not (self.root / name).exists() and not (self.root / (name + PARTIAL)).exists():
                return name
            moment += datetime.timedelta(microseconds=1)

    def _write(self, pointer: Pointer) -> None:
        document = {
            "schema_version": SCHEMA_VERSION,
            "current": pointer.current,
            "previous": pointer.previous,
        }
        staged = self.root / (POINTER + ".new")
        with staged.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        staged.replace(self.root / POINTER)

    def publish(self, name: str) -> Pointer:
        """Make the index ``name`` live; the live one becomes the previous."""
        if NAME.fullmatch(name) is None or not (self.root / name).is_dir():
            raise StoreError(f"{name!r} is not an index in {self.root.as_posix()}")
        old = self.pointer()
        pointer = Pointer(name, None if old is None else old.current)
        self._write(pointer)
        return pointer

    def roll_back(self) -> Pointer:
        """Make the previous index live again; the live one becomes the previous."""
        old = self.pointer()
        if old is None or old.previous is None:
            raise StoreError(f"{self.root.as_posix()} has no previous index to switch back to")
        if not (self.root / old.previous).is_dir():
            raise StoreError(f"the previous index {old.previous} is gone")
        pointer = Pointer(old.previous, old.current)
        self._write(pointer)
        return pointer

    def prune(self, *, keep: int) -> list[str]:
        """Delete the indexes that are neither live nor, with ``keep`` of 2 or more, the
        previous one, and any left half-written. Return their names. Only directories
        named as this store names them are touched. One that cannot be deleted yet, as on
        Windows while a reader still has it open, is left for a later prune."""
        if keep < 1:
            raise StoreError("keep at least the live index")
        pointer = self.pointer()
        kept: set[str] = set()
        if pointer is not None:
            kept.add(pointer.current)
            if keep >= 2 and pointer.previous is not None:
                kept.add(pointer.previous)
        removed: list[str] = []
        for path in sorted(self.root.iterdir()):
            ours = NAME.fullmatch(path.name.removesuffix(PARTIAL)) is not None
            if ours and path.name not in kept and path.is_dir() and not path.is_symlink():
                try:
                    shutil.rmtree(path)
                except OSError:
                    continue
                removed.append(path.name)
        return removed

    @contextlib.contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the store's lock: one update at a time. A lock left by an update that was
        killed must be deleted by hand, once no update is running."""
        self.root.mkdir(parents=True, exist_ok=True)
        lock = self.root / LOCK
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise StoreError(
                f"{lock.as_posix()} exists: another update is running, or one was killed; "
                "delete it once no update is running"
            ) from None
        os.close(descriptor)
        try:
            yield
        finally:
            lock.unlink()
