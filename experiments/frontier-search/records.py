"""Read the declarations of Mathlib, Physlib and PhyslibFrontier at Frontier's pins, and of
Mathlib at the frozen index's commit. Nothing from a checkout is run.

Usage: python records.py SOURCES_DIR WORK_DIR [CHECKOUT ...]
SOURCES_DIR holds the checkouts `mathlib`, `physlib`, `frontier` and `mathlib-frozen`: all of them
are read unless some are named.
"""

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from common import save, say

from physrag.dense.records import SourceRecords

ROOTS = {
    "mathlib": "Mathlib",
    "mathlib-frozen": "Mathlib",
    "physlib": "Physlib",
    "frontier": "PhyslibFrontier",
}


def read(job: tuple[str, str, str]) -> str:
    checkout, sources, work = job
    root = Path(sources) / checkout
    # SourceRecords uses only these two fields of a registry source.
    source = cast("Any", SimpleNamespace(id=checkout, subdirectory=""))
    records = SourceRecords(source)
    for path in sorted((root / ROOTS[checkout]).rglob("*.lean")):
        records.add(path.relative_to(root).as_posix(), path.read_text("utf8"))
    rows = [
        [r.path, r.line, r.kind, r.name, r.module, r.doc, r.statement, r.text()]
        for r in records.all()
    ]
    save(Path(work) / f"records-{checkout}.json", rows)
    return f"{checkout}: {len(rows)} declarations"


if __name__ == "__main__":
    with ProcessPoolExecutor(4) as pool:
        for line in pool.map(
            read, [(name, sys.argv[1], sys.argv[2]) for name in sys.argv[3:] or ROOTS]
        ):
            say(line)
