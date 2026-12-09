"""Why MathlibQR targets are missing from the index: same last name elsewhere, or module absent.

usage: python -I missing.py <index store> <repo root> <MathlibQR.json>
"""

import json
import sys
from pathlib import Path

from physrag.dense.index import DenseIndex
from physrag.dense.store import live_index
from physrag.lookup.engine import Lookup
from physrag.lookup.oracle import libraries_of_rows
from physrag.lookup.order import load_order
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


store, repo, data = (Path(a) for a in sys.argv[1:4])
registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
index = DenseIndex(live_index(store))
lookup = Lookup(index, order, registry.sources)
libraries = libraries_of_rows(lookup)
maths = [r for r, lib in enumerate(libraries) if lib == "mathlib"]
names = {str(index.rows[r][4]) for r in maths}
modules = {}
for r in maths:
    modules.setdefault(str(index.rows[r][1]), 0)
    modules[str(index.rows[r][1])] += 1
show("a row:", index.rows[maths[0]][:6])
last = {}
for n in names:
    last.setdefault(n.rsplit(".", 1)[-1], []).append(n)
for rec in json.loads(data.read_text(encoding="utf-8")):
    if rec["full_name"] in names:
        continue
    path = rec["file"].split(":")[0]
    tail = rec["full_name"].rsplit(".", 1)[-1]
    same = sorted(last.get(tail, []))[:4]
    in_module = modules.get(path, 0)
    show(
        f"{rec['kind']:9} {rec['full_name']:48} file in index: {in_module:4} rows; same last "
        f"part: {same}"
    )
