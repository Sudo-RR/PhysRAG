"""Shared set-up for the graph experiments: the lookup, the queries, their scores, and the
mapping from index rows to graph nodes. Scratch prototype.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import CANDIDATES, Lookup, namespace_first
from physrag.lookup.oracle import libraries_of_rows, similarities
from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry

FILES = [
    "benchmarks/known-answers.yaml",
    "benchmarks/query-sets/mathlib-100.yaml",
    "benchmarks/query-sets/mathlib-1000.yaml",
    "benchmarks/query-sets/mathlib-undergrad.yaml",
    "benchmarks/query-sets/mathlib-overview.yaml",
    "benchmarks/query-sets/physlib-api-maps.yaml",
]
TYPE, PROOF, VALUE = 1, 2, 4
F_PRIVATE, F_GENERATED, F_TAUCETI = 1, 2, 4


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = True) -> None:
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


@dataclass
class Graph:
    out_indptr: np.ndarray
    out_indices: np.ndarray
    out_kinds: np.ndarray
    in_indptr: np.ndarray
    in_indices: np.ndarray
    in_kinds: np.ndarray
    env: np.ndarray
    owned: np.ndarray
    flags: np.ndarray
    module: np.ndarray
    names: list[str]
    manifest: dict

    @property
    def n(self) -> int:
        return len(self.names)

    def env_of(self, source: str, *, owned: bool = True) -> int:
        for i, e in enumerate(self.manifest["environments"]):
            if e.get("source") == source and bool(e.get("owned")) == owned:
                return i
        raise KeyError(source)


def load_graph(directory: Path) -> Graph:
    """A graph from physrag graph build, checked by physrag.graph.store.load_graph. Flags are
    remapped for these scripts: 1 private, 2 generated, 4 Tau Ceti (never set: the build
    leaves Tau Ceti out)."""
    from physrag.graph import store

    graph = store.load_graph(directory)
    a = graph.arrays
    flags = np.asarray(a["node_flags"])
    mine = (((flags & store.PRIVATE) > 0) * 1 + ((flags & store.GENERATED) > 0) * 2).astype(
        np.uint8
    )
    envs = []
    for e in graph.environments:
        envs.append(
            {
                "source": e["source"],
                "revision": e["revision"],
                "owned": e["role"] == "library",
                "role": e["role"],
                "referencedBy": e["referencedBy"],
            }
        )
    manifest = {**graph.manifest, "environments": envs}
    return Graph(
        np.asarray(a["out_indptr"]),
        np.asarray(a["out_indices"]),
        np.asarray(a["out_kinds"]),
        np.asarray(a["in_indptr"]),
        np.asarray(a["in_indices"]),
        np.asarray(a["in_kinds"]),
        np.asarray(a["node_env"]),
        ((flags & store.OWNED) > 0).astype(np.int8),
        mine,
        np.asarray(a["node_module"]),
        list(graph.names),
        manifest,
    )


def neighbours(g: Graph, nodes: np.ndarray, mask: int, direction: str) -> np.ndarray:
    """All neighbours of nodes along edges whose kind bits meet mask, in one direction."""
    if direction == "out":
        indptr, indices, kinds = g.out_indptr, g.out_indices, g.out_kinds
    else:
        indptr, indices, kinds = g.in_indptr, g.in_indices, g.in_kinds
    if len(nodes) == 0:
        return np.empty(0, dtype=np.int64)
    starts, ends = indptr[nodes], indptr[nodes + 1]
    lengths = ends - starts
    total = int(lengths.sum())
    if total == 0:
        return np.empty(0, dtype=np.int64)
    # Gather slices without a Python loop.
    offsets = np.repeat(starts - np.r_[0, np.cumsum(lengths)[:-1]], lengths)
    pos = np.arange(total) + offsets
    keep = (kinds[pos] & mask) > 0
    return indices[pos[keep]].astype(np.int64)


class Setup:
    """The frozen index, the lookup, the queries of one split, and row -> node maps."""

    def __init__(self, store: Path, repo: Path, vectors: Path, graph_dir: Path, held_out: bool):
        t = time.perf_counter()
        registry = load_registry(repo / "config/sources.yaml")
        self.order = load_order(repo / "config/lookup.yaml", registry)
        self.index = DenseIndex(live_index(store))
        self.lookup = Lookup(self.index, self.order, registry.sources)
        self.libraries = libraries_of_rows(self.lookup)
        self.rows = self.index.rows
        self.names = [str(r[4]) for r in self.rows]
        self.queries = []
        for file in FILES:
            for known in load_known_answers(repo / file, self.order):
                if known.held_out == held_out:
                    self.queries.append((file, known))
        self.Q = np.load(vectors)
        if len(self.Q) != len(self.queries):
            raise SystemExit(f"{len(self.Q)} vectors for {len(self.queries)} queries")
        lib_ids = sorted({lib for lib in self.libraries if lib})
        self.lib_code = {lib: i for i, lib in enumerate(lib_ids)}
        self.row_lib = np.array([self.lib_code[lib] if lib else -1 for lib in self.libraries])
        self.lib_rows = {lib: np.flatnonzero(self.row_lib == c) for lib, c in self.lib_code.items()}
        by_name: dict[str, list[int]] = {}
        for row, name in enumerate(self.names):
            if self.libraries[row]:
                by_name.setdefault(name, []).append(row)
        self.accepted = []
        for _, known in self.queries:
            c = self.lib_code[known.library]
            self.accepted.append(
                {r for a in known.answers for r in by_name.get(a, ()) if self.row_lib[r] == c}
            )
        self.S = np.stack(
            [similarities(self.lookup, self.Q[i : i + 1]) for i in range(len(self.queries))]
        )
        show(f"set-up: {len(self.queries)} queries, scores in {time.perf_counter() - t:.0f}s")
        # Graph and the exact join: row -> node in the row's own environment.
        self.g = load_graph(graph_dir)
        env_for_source = {s: self.g.env_of(s) for s in ("mathlib", "physlib")}
        lookup_node: dict[tuple[int, str], int] = {}
        for node, name in enumerate(self.g.names):
            if self.g.owned[node]:
                lookup_node[(int(self.g.env[node]), name)] = node
        self.row_node = np.full(len(self.rows), -1, dtype=np.int64)
        for row, r in enumerate(self.rows):
            node = lookup_node.get((env_for_source[str(r[0])], str(r[4])))
            if node is not None:
                self.row_node[row] = node
        # node -> rows (a node may stand for several rows); only rows the lookup serves.
        self.node_rows: dict[int, list[int]] = {}
        for row in np.flatnonzero((self.row_node >= 0) & (self.row_lib >= 0)):
            self.node_rows.setdefault(int(self.row_node[row]), []).append(int(row))
        self.node_is_row = np.zeros(self.g.n, dtype=bool)
        self.node_is_row[list(self.node_rows)] = True
        self.node_lib = np.full(self.g.n, -1, dtype=np.int64)
        for node, rs in self.node_rows.items():
            self.node_lib[node] = self.row_lib[rs[0]]
        # Heuristic, labelled: Physlib's Mathlib (fc4f59e) names -> indexed Mathlib (e97ceade) nodes
        # with the same exact name. Never an identity; used only where an experiment says so.
        self.heuristic_map = np.full(self.g.n, -1, dtype=np.int64)
        math_env = env_for_source["mathlib"]
        for i, e in enumerate(self.g.manifest["environments"]):
            if e.get("source") == "mathlib" and not e.get("owned"):
                for node in np.flatnonzero(self.g.env == i):
                    target = lookup_node.get((math_env, self.g.names[node]))
                    if target is not None:
                        self.heuristic_map[node] = target
        show(
            f"join: {int((self.row_node >= 0).sum()):,} of {len(self.rows):,} rows have a node; "
            f"heuristic Mathlib name map covers {int((self.heuristic_map >= 0).sum()):,} nodes; "
            f"total {time.perf_counter() - t:.0f}s"
        )

    def ranked(self, i: int, library: str, k: int = CANDIDATES) -> np.ndarray:
        rows_ = self.lib_rows[library]
        scores = self.S[i][rows_]
        kk = min(CANDIDATES, len(rows_))
        top = np.argpartition(-scores, kk - 1)[:kk]
        order_ = top[np.lexsort((rows_[top], -scores[top]))]
        hits = [Hit(int(rows_[j]), float(scores[j])) for j in order_]
        out = [h.row for h in namespace_first(hits, self.names.__getitem__, CANDIDATES)]
        return np.array(out[:k], dtype=np.int64)

    def first_accepted(self, i: int, ranked) -> int | None:
        for position, row in enumerate(ranked, start=1):
            if int(row) in self.accepted[i]:
                return position
        return None
