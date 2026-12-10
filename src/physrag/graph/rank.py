"""Graph-assisted ranking: lift what a query's best hits are about. Experimental and opt-in:
only ``physrag quality --graph`` uses it.

For a library it applies to, take the lookup's first :data:`SEEDS` hits in its own order, and
follow their ``TYPE`` references: the declarations named in their statements. Each
declaration reached scores the sum of 1/rank over the seeds that name it, divided by the
query's largest such sum, so the score is between 0 and 1. The best :data:`EXTRA` reached
declarations that are not already candidates join the candidates with their own cosine
similarity, and every reached row gains :data:`WEIGHT` times its score in the lookup's
namespace-first ordering. Candidates are never removed, and an exact name is answered before
any ranking.

The relation, seeds, weight and the libraries it applies to were chosen on the tuning queries
on 10 December 2026: ``docs/graph.md`` says how they did on the held-out queries.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from physrag.dense.embed import Vectors
from physrag.dense.index import DenseIndex, Hit
from physrag.graph.join import check_revisions, join_rows
from physrag.graph.store import TYPE, Graph

SEEDS: Final = 10
EXTRA: Final = 200
WEIGHT: Final = 0.03
LIBRARIES: Final = frozenset({"mathlib"})


@dataclass(frozen=True)
class Lift:
    """What the graph adds to one library's ranking: new candidates and per-row lifts."""

    extra: tuple[Hit, ...]
    lifts: Mapping[int, float]


class GraphRanking:
    """The graph joined to an index, ready to lift a library's candidates."""

    def __init__(
        self,
        graph: Graph,
        index: DenseIndex,
        spans: Mapping[str, Sequence[tuple[int, int]]],
        *,
        libraries: frozenset[str] = LIBRARIES,
        weight: float = WEIGHT,
        seeds: int = SEEDS,
        extra: int = EXTRA,
    ) -> None:
        """``spans`` gives each lookup library's rows. Raises GraphError unless the index
        holds every source at the graph's revision."""
        check_revisions(graph, index.manifest["corpus"])
        self.graph = graph
        self.index = index
        self.libraries = libraries
        self.weight = weight
        self.seeds = seeds
        self.extra = extra
        join = join_rows(graph, index.rows)
        self.row_node = join.row_node
        self.joined = sum(join.joined.values())
        # For each library, the rows that stand for each node.
        self._rows: dict[str, dict[int, list[int]]] = {}
        for library in libraries:
            table: dict[int, list[int]] = {}
            for low, high in spans.get(library, ()):
                for row in range(low, high):
                    node = int(self.row_node[row])
                    if node >= 0:
                        table.setdefault(node, []).append(row)
            self._rows[library] = table

    def status(self) -> dict[str, Any]:
        return {
            "graph": self.graph.digest,
            "libraries": sorted(self.libraries),
            "relation": "type out",
            "seeds": self.seeds,
            "extra": self.extra,
            "weight": self.weight,
            "joinedRows": self.joined,
        }

    def lift(
        self, library: str, first: Sequence[int], candidates: Sequence[Hit], vector: Vectors
    ) -> Lift:
        """The lift for a library whose first rows, in the lookup's order, are ``first``."""
        table = self._rows.get(library)
        if table is None:
            return Lift((), {})
        a = self.graph.arrays
        indptr, indices, kinds = a["out_indptr"], a["out_indices"], a["out_kinds"]
        sums: dict[int, float] = {}
        for rank, row in enumerate(first[: self.seeds], start=1):
            node = int(self.row_node[row])
            if node < 0:
                continue
            low, high = int(indptr[node]), int(indptr[node + 1])
            reached = np.unique(indices[low:high][(kinds[low:high] & TYPE) > 0])
            for target in reached.tolist():
                for target_row in table.get(int(target), ()):
                    sums[target_row] = sums.get(target_row, 0.0) + 1.0 / rank
        top = max(sums.values(), default=0.0)
        if top <= 0:
            return Lift((), {})
        lifts = {row: self.weight * value / top for row, value in sums.items()}
        held = {hit.row for hit in candidates}
        new = sorted((row for row in sums if row not in held), key=lambda r: (-sums[r], r))
        new = new[: self.extra]
        if not new:
            return Lift((), lifts)
        rows = np.asarray(new, dtype=np.int64)
        scores = np.asarray(self.index.vectors[rows]) @ np.asarray(vector, dtype=np.float32)[0]
        extra = tuple(Hit(int(r), float(s)) for r, s in zip(rows, scores, strict=True))
        return Lift(extra, lifts)
