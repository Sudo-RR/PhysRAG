"""The first tag object PhysRAG saw for each tag, so a tag that later moves is refused
(SPECIFICATION §9.1: "reject moved or unverifiable tags").

This is trust on first use: a tag that had already moved before PhysRAG first saw it
cannot be caught here. The ledger lives in the resolution cache; deleting it resets it.
"""

from __future__ import annotations

import json
from pathlib import Path


class LedgerCorrupt(Exception):
    """The ledger file exists but is not the JSON object this module writes."""


class TagLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._entries: dict[str, dict[str, str]] = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
                raise LedgerCorrupt(f"{path} cannot be read: {error}") from None
            if not isinstance(loaded, dict) or not all(
                isinstance(tags, dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in tags.items())
                for tags in loaded.values()
            ):
                raise LedgerCorrupt(f"{path} is not a tag ledger")
            self._entries = loaded

    def first_seen(self, repository: str, tag: str) -> str | None:
        return self._entries.get(repository, {}).get(tag)

    def record(self, repository: str, tag: str, object_id: str) -> None:
        """Remember the object a tag first pointed at. Later sightings never overwrite it."""
        self._entries.setdefault(repository, {}).setdefault(tag, object_id)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(self._entries, indent=2, sort_keys=True) + "\n", "utf-8")
        temporary.replace(self.path)
