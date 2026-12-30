"""Plain-English descriptions of Mathlib's declarations, for the combined search.

Most of Mathlib has no doc comment. LeanSearch v2's authors published a description of each
declaration, written by a language model, and ``--combined`` reads them beside the index's own
texts, joined by full name (experiments/leanexplore-bench, fourth round). They are untrusted
text: they are searched and scored, and never returned.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

from physrag.dense.models import DESCRIPTIONS, ModelError, local_path, read_verified

if TYPE_CHECKING:
    from physrag.lookup.engine import Lookup

LIBRARY: Final = "mathlib"
"""The library described."""


def descriptions_by_name(models_dir: Path) -> dict[str, str]:
    """Each described declaration's description, by full name, from the checked file."""
    (file,) = DESCRIPTIONS.files
    path = local_path(models_dir, DESCRIPTIONS, file)
    if not path.exists():
        raise ModelError(
            f"{path.as_posix()} is missing; run physrag dense fetch --model {DESCRIPTIONS.id}"
        )
    found: dict[str, str] = {}
    for line in read_verified(path, file).splitlines():
        entry = json.loads(line)
        parts = (entry["informal_name"], entry["informal_description"])
        text = "\n".join(part for part in parts if part)
        if text:
            found.setdefault(".".join(map(str, entry["name"])), text)
    return found


def load_descriptions(lookup: Lookup, models_dir: Path) -> Mapping[int, str]:
    """The description of each row of :data:`LIBRARY` that has one. An index without that
    library needs no file."""
    if all(library.id != LIBRARY for library in lookup.order.libraries):
        return {}
    rows: dict[str, list[int]] = {}
    for low, high in lookup.spans(LIBRARY):
        for row in range(low, high):
            rows.setdefault(str(lookup.index.rows[row][4]), []).append(row)
    if not rows:
        return {}
    by_name = descriptions_by_name(models_dir)
    return {row: by_name[name] for name, held in rows.items() if name in by_name for row in held}
