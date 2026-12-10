"""Classify the frozen index's names that City's exact join (tools/check_physrag_join.py)
misses, and count City's declarations by indicator. Diagnostic only: the classes are guesses
from names and files, and nothing here joins a row.

usage: python -I join_classes.py <graph dir> <index store> <join.json>
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from physrag.dense.index import DenseIndex
from physrag.dense.store import live_index
from physrag.graph.store import GENERATED, OWNED, PRIVATE, load_graph


def show(*parts: object) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(" ".join(str(part) for part in parts) + "\n")


graph_dir, store, join_file = (Path(a) for a in sys.argv[1:4])
graph = load_graph(graph_dir)
names = graph.names
env = np.asarray(graph.arrays["node_env"])
flags = np.asarray(graph.arrays["node_flags"])
owned = ((flags & OWNED) > 0).astype(np.int8)
node_module = np.asarray(graph.arrays["node_module"])
own_env = {
    str(source): graph.library_environment(str(source)) for source in graph.manifest["libraries"]
}


class _Paths:
    """A node's source path, from its module, as City recorded it."""

    def get(self, key: str) -> str | None:
        module = int(node_module[int(key)])
        return graph.module_paths[module] if module >= 0 else None


paths = _Paths()
rows = DenseIndex(live_index(store), verify=False).rows
join = json.loads(join_file.read_text(encoding="utf-8"))

# City declarations by library: exact name -> node, last component -> names, private suffixes.
exact: dict[str, dict[str, int]] = {s: {} for s in own_env}
by_last: dict[str, dict[str, list[int]]] = {s: defaultdict(list) for s in own_env}
src_of = {i: s for s, i in own_env.items()}
for n, name in enumerate(names):
    if not owned[n]:
        continue
    s = src_of[int(env[n])]
    exact[s][name] = n
    plain = name
    if name.startswith("_private."):
        # _private.<Module>.<num>.<name>: keep what follows the numeric component.
        parts = name.split(".")
        for i, p in enumerate(parts):
            if p.isdigit():
                plain = ".".join(parts[i + 1 :])
                break
    by_last[s][plain.rsplit(".", 1)[-1]].append(n)
    if plain != name:
        by_last[s]["\0" + plain].append(n)

rowinfo = {}
for s, p, line, kind, name in rows:
    rowinfo.setdefault((s, name), (p, line, kind))

classes: Counter = Counter()
examples: dict = {}
for s, name in join["missingNames"]:
    path, line, kind = rowinfo[(s, name)]
    if "$" in name:
        c = "macro-generated name template ($...)"
    elif by_last[s].get("\0" + name):
        c = "private in City (exact name only under _private.)"
    else:
        last = name.rsplit(".", 1)[-1]
        cands = [n for n in by_last[s].get(last, []) if paths.get(str(n)) == path]
        longer = [n for n in cands if names[n].endswith("." + name) or names[n] == name]
        if longer:
            c = "City name has a namespace the index row lacks (same file)"
        elif cands:
            c = "same last component in same file, different prefix"
        elif by_last[s].get(last):
            c = "last component exists only in other files"
        elif kind in ("instance",):
            c = "instance name not in City"
        else:
            c = "no City declaration with that last component"
    classes[(s, c)] += 1
    examples.setdefault((s, c), (name, path, line, kind))
for (s, c), v in sorted(classes.items()):
    show(f"{s:8} {v:5}  {c}   e.g. {examples[(s, c)]}")

# Coverage the other way: City declarations that are user-facing candidates. The graph
# already leaves out the modules the registry excludes, such as Tau Ceti.
for s, e in own_env.items():
    sel = (env == e) & (owned == 1)
    priv = sel & ((flags & PRIVATE) > 0)
    gen = sel & ((flags & GENERATED) > 0)
    plain = sel & ((flags & (PRIVATE | GENERATED)) == 0)
    indexed = {name for (src, name) in rowinfo if src == s}
    joined_plain = sum(1 for n in np.flatnonzero(plain) if names[n] in indexed)
    show(
        f"{s}: City declarations kept {int(sel.sum()):,}; private {int(priv.sum()):,}; "
        f"generated {int(gen.sum()):,}; neither {int(plain.sum()):,}, of which in the index "
        f"{joined_plain:,}"
    )
    for label, mask in (("private", priv), ("generated", gen)):
        hit = sum(1 for n in np.flatnonzero(mask) if names[n] in indexed)
        show(f"   {label} declarations whose exact name is an index row: {hit:,}")
