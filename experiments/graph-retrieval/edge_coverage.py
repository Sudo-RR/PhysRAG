"""Phase I edge coverage: for the graph's references, by kind and by the environment of each
end, how many join an indexed row at each end, and how many pass through private or generated
declarations.

usage: python -I edge_coverage.py <index store> <graph dir> <out json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

from physrag.dense.index import DenseIndex
from physrag.dense.store import live_index
from physrag.graph.join import join_rows
from physrag.graph.store import GENERATED, OWNED, PRIVATE, PROOF, TYPE, VALUE, load_graph


def show(*parts: object) -> None:
    sys.stdout.write(" ".join(str(p) for p in parts) + "\n")
    sys.stdout.flush()


store, graph_dir, out = (Path(a) for a in sys.argv[1:4])
index = DenseIndex(live_index(store), verify=False)
graph = load_graph(graph_dir)
a = graph.arrays
join = join_rows(graph, index.rows)
n = len(a["node_env"])
indexed = np.zeros(n, dtype=bool)
nodes = join.row_node[join.row_node >= 0]
indexed[nodes] = True
env = np.asarray(a["node_env"])
flags = np.asarray(a["node_flags"])
envs = graph.environments
names = {i: f"{e['source']}@{str(e['revision'])[:12]} ({e['role']})" for i, e in enumerate(envs)}
indptr = np.asarray(a["out_indptr"])
targets = np.asarray(a["out_indices"]).astype(np.int64)
kinds = np.asarray(a["out_kinds"])
sources = np.repeat(np.arange(n), np.diff(indptr))
report: dict[str, object] = {
    "graph": graph.digest,
    "index": index.manifest.get("digest"),
    "edges": len(targets),
}
show(f"graph {graph.digest[:19]}: {n:,} nodes, {len(targets):,} merged edges")
show(
    "environments:",
    "; ".join(
        f"{i} {v}: {(env == i).sum():,} nodes, owned {((env == i) & ((flags & OWNED) > 0)).sum():,}"
        for i, v in names.items()
    ),
)
rows = []
for kind_name, bit in (("type", TYPE), ("proof", PROOF), ("value", VALUE)):
    sel = (kinds & bit) > 0
    s, t = sources[sel], targets[sel]
    for se in sorted(set(env[s].tolist())):
        for te in sorted(set(env[t[env[s] == se]].tolist())):
            m = (env[s] == se) & (env[t] == te)
            ss, tt = s[m], t[m]
            entry = {
                "kind": kind_name,
                "from": names[se],
                "to": names[te],
                "edges": int(m.sum()),
                "fromIndexed": int(indexed[ss].sum()),
                "bothIndexed": int((indexed[ss] & indexed[tt]).sum()),
                "fromIndexedToHidden": int(
                    (indexed[ss] & ((flags[tt] & (PRIVATE | GENERATED)) > 0)).sum()
                ),
                "fromIndexedToUnindexed": int((indexed[ss] & ~indexed[tt]).sum()),
            }
            rows.append(entry)
            show(
                f"{kind_name:5} {names[se]:45} -> {names[te]:45} {entry['edges']:>11,} edges; "
                f"from an indexed row {entry['fromIndexed']:>11,}; "
                f"both ends indexed {entry['bothIndexed']:>11,}; indexed -> private/generated "
                f"{entry['fromIndexedToHidden']:>10,}; indexed -> unindexed "
                f"{entry['fromIndexedToUnindexed']:>10,}"
            )
report["byKind"] = rows
# Out-degree of indexed rows along TYPE: how many have no outgoing type edge to an indexed row.
type_sel = (kinds & TYPE) > 0
to_indexed = np.zeros(n, dtype=np.int64)
np.add.at(to_indexed, sources[type_sel & indexed[targets]], 1)
idx_nodes = np.flatnonzero(indexed)
for label, e in (("mathlib", 0), ("physlib", None)):
    sel = idx_nodes[env[idx_nodes] == e] if e is not None else idx_nodes[env[idx_nodes] != 0]
    d = to_indexed[sel]
    stat = {
        "nodes": len(sel),
        "noTypeEdgeToIndexed": int((d == 0).sum()),
        "median": float(np.median(d)),
        "p95": float(np.percentile(d, 95)),
        "max": int(d.max()),
    }
    report[f"typeOutDegree:{label}"] = stat
    show(
        f"indexed {label} rows: TYPE edges to indexed rows: none {stat['noTypeEdgeToIndexed']:,} "
        f"of {stat['nodes']:,}; median {stat['median']:.0f}, p95 {stat['p95']:.0f}, max "
        f"{stat['max']:,}"
    )
out.write_text(json.dumps(report, indent=1), encoding="utf-8")
