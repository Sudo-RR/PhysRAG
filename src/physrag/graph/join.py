"""The exact join between an index's rows and a graph's nodes.

A row ``[source, path, line, kind, name]`` joins the node of the same exact name in the
environment of the same source, and only if the index and the graph hold the same revision of
that source. Nothing else counts: no case folding, no stripping of ``_private`` prefixes, no
guessing from a line number. Rows that do not join are reported, with diagnostic classes that
never become joins.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from physrag.graph.store import GENERATED, OWNED, PRIVATE, Graph, GraphError


@dataclass(frozen=True)
class Join:
    """Each row's node, or -1, and what did not join."""

    row_node: npt.NDArray[np.int64]
    rows: int
    joined: Mapping[str, int]
    missing: Mapping[str, int]
    duplicates: int
    """Rows whose (source, name) is also another row's."""
    path_mismatches: int
    """Joined rows whose path differs from the declaration's module path in the graph."""


def check_revisions(graph: Graph, corpus: Sequence[Mapping[str, Any]]) -> None:
    """Raise unless every source of the index's corpus is a library of the graph at the same
    revision."""
    for entry in corpus:
        source, commit = str(entry["source"]), str(entry["commit"])
        library = graph.manifest["libraries"].get(source)
        if library is None:
            raise GraphError(f"the graph holds no library {source!r}")
        if library["revision"] != commit:
            raise GraphError(
                f"{source}: the index is at {commit[:12]} but the graph at "
                f"{str(library['revision'])[:12]}; their names cannot be joined"
            )


def join_rows(graph: Graph, rows: Sequence[Sequence[object]]) -> Join:
    """Join every row to a node by exact (source, name)."""
    index = graph.node_index()
    environments = {
        source: graph.library_environment(source) for source in graph.manifest["libraries"]
    }
    node_module = graph.arrays["node_module"]
    row_node = np.full(len(rows), -1, dtype=np.int64)
    joined: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    seen: Counter[tuple[str, str]] = Counter()
    mismatches = 0
    for row, (source, path, _line, _kind, name) in enumerate(rows):
        key = (str(source), str(name))
        seen[key] += 1
        env = environments.get(str(source))
        node = None if env is None else index.get((env, str(name)))
        if node is None:
            missing[str(source)] += 1
            continue
        row_node[row] = node
        joined[str(source)] += 1
        module = int(node_module[node])
        if module >= 0 and graph.module_paths[module] != str(path):
            mismatches += 1
    duplicates = sum(count for count in seen.values() if count > 1)
    return Join(row_node, len(rows), dict(joined), dict(missing), duplicates, mismatches)


def declared_coverage(graph: Graph, join: Join) -> dict[str, dict[str, int]]:
    """For each library: how many declarations the graph holds, by private and generated
    indicator, and how many of each some row joins."""
    flags = graph.arrays["node_flags"]
    env = graph.arrays["node_env"]
    hit = np.zeros(graph.size, dtype=bool)
    hit[join.row_node[join.row_node >= 0]] = True
    report: dict[str, dict[str, int]] = {}
    for source in graph.manifest["libraries"]:
        mine = (env == graph.library_environment(source)) & ((flags & OWNED) > 0)
        private = mine & ((flags & PRIVATE) > 0)
        generated = mine & ((flags & GENERATED) > 0)
        plain = mine & ((flags & (PRIVATE | GENERATED)) == 0)
        report[source] = {
            "declarations": int(mine.sum()),
            "private": int(private.sum()),
            "privateJoined": int((private & hit).sum()),
            "generated": int(generated.sum()),
            "generatedJoined": int((generated & hit).sum()),
            "neither": int(plain.sum()),
            "neitherJoined": int((plain & hit).sum()),
        }
    return report
