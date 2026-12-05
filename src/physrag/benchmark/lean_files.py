"""The Lean files under a source's roots at one commit, read from Git objects.

Shared by baseline A and the dense index, so both read exactly the same files and skip
the same ones. Nothing is checked out, and links are never followed.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Final

from physrag.benchmark.common import clean, root_module
from physrag.registry.models import Source
from physrag.resolve.git import CachedRepository, TreeFile

READ_BATCH_BYTES: Final = 64 * 1024 * 1024
_REGULAR_FILE_MODES: Final = frozenset({"100644", "100755"})


class CorpusTooLarge(Exception):
    """The Lean files under a source's roots exceed the size limit."""


def _batches(entries: Sequence[TreeFile], limit: int) -> Iterator[list[TreeFile]]:
    batch: list[TreeFile] = []
    size = 0
    for entry in entries:
        if batch and size + (entry.size or 0) > limit:
            yield batch
            batch, size = [], 0
        batch.append(entry)
        size += entry.size or 0
    if batch:
        yield batch


class LeanFiles:
    """The regular Lean files under ``source``'s roots at ``commit``, in tree order.

    Files that are not regular, have unprintable paths or exceed ``max_file_bytes`` are
    listed in ``skipped`` at once; files that are not valid UTF-8 join them as they are
    read. Raises ``CorpusTooLarge`` if the files to read exceed ``max_source_bytes``."""

    def __init__(
        self,
        source: Source,
        repository: CachedRepository,
        commit: str,
        *,
        max_file_bytes: int,
        max_source_bytes: int,
    ) -> None:
        self.source = source
        self.commit = commit
        self.tree = repository.tree(commit)
        self.skipped: list[tuple[str, str]] = []
        self._repository = repository
        self._wanted: list[TreeFile] = []
        for entry in repository.list_files(commit):
            if root_module(source, entry.path) is None:
                continue
            reason = None
            if entry.kind != "blob" or entry.mode not in _REGULAR_FILE_MODES:
                reason = "not a regular file; links are never followed"
            elif not entry.path.isprintable():
                reason = "its path has unprintable characters"
            elif entry.size is None or entry.size > max_file_bytes:
                reason = f"larger than {max_file_bytes} bytes"
            if reason is None:
                self._wanted.append(entry)
            else:
                self.skipped.append((clean(entry.path, 300), reason))
        total = sum(entry.size or 0 for entry in self._wanted)
        if total > max_source_bytes:
            raise CorpusTooLarge(
                f"{source.id}: {total} bytes of Lean files under the roots; the limit is "
                f"{max_source_bytes}"
            )

    def read(self) -> Iterator[tuple[str, str, int]]:
        """Each file's path, text and size in bytes, read ``READ_BATCH_BYTES`` at a time.
        Read once: files that are not valid UTF-8 are added to ``skipped`` as they are met."""
        for batch in _batches(self._wanted, READ_BATCH_BYTES):
            objects = self._repository.read_objects([entry.object_id for entry in batch])
            for entry in batch:
                data = objects[entry.object_id][1]
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    self.skipped.append((clean(entry.path, 300), "not valid UTF-8"))
                    continue
                yield entry.path, text, len(data)
