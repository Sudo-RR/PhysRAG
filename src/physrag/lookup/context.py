"""Evidence packets: what an agent needs to use a declaration, without reading its file.

A packet holds the declaration's exact name, its complete elaborated signature, its module
and the import that brings it in, its docstring, the source revision it comes from and, with
a graph, a few declarations its statement names. Signatures are never shortened: a packet
that cannot fit its budget drops prerequisites first, then shortens the docstring at a
paragraph, and says so. The packet is data taken from upstream sources, never instructions.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from physrag.dense.index import DenseIndex
from physrag.graph.join import check_revisions, join_rows
from physrag.graph.store import TYPE, Graph, GraphError, degree, neighbours

EVIDENCE: Final = "evidence.bin"
EVIDENCE_OFFSETS: Final = "evidence-offsets.npy"
DEFAULT_BUDGET: Final = 4000
MAX_BUDGET: Final = 64_000
DEFAULT_PREREQUISITES: Final = 5
MAX_PREREQUISITES: Final = 20
_ELLIPSIS: Final = " …"


class ContextError(ValueError):
    """The index holds no evidence, or a request is out of range."""


@dataclass(frozen=True, slots=True)
class Evidence:
    module: str
    doc: str
    signature: str


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            hasher.update(chunk)
    return f"sha256:{hasher.hexdigest()}"


def _size(packet: dict[str, Any]) -> int:
    return len(json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode())


def _shorter_doc(doc: str, room: int) -> str:
    """The longest run of whole paragraphs of ``doc`` within ``room`` bytes, or ""."""
    kept = ""
    for paragraph in doc.split("\n\n"):
        candidate = f"{kept}\n\n{paragraph}" if kept else paragraph
        if len(json.dumps(candidate + _ELLIPSIS, ensure_ascii=False).encode()) - 2 > room:
            break
        kept = candidate
    return kept + _ELLIPSIS if kept else ""


class ContextEngine:
    """Packets for the declarations of an index built with evidence, such as the V2 index."""

    def __init__(
        self, index: DenseIndex, graph: Graph | None = None, *, verify: bool = True
    ) -> None:
        """Open the evidence of ``index``. With ``verify``, the default, each evidence file's
        SHA-256 must match the index's manifest, so a changed file is never served."""
        path = index.path
        files = index.manifest["files"]
        if EVIDENCE not in files or EVIDENCE_OFFSETS not in files:
            raise ContextError(f"{path.as_posix()} holds no evidence; build a V2 index")
        if verify:
            for name in (EVIDENCE, EVIDENCE_OFFSETS):
                found = _sha256(path / name)
                if found != files[name]:
                    raise ContextError(f"{path.as_posix()}: {name} does not match the manifest")
        count = len(index.rows)
        offsets = np.load(path / EVIDENCE_OFFSETS, mmap_mode="r", allow_pickle=False)
        size = (path / EVIDENCE).stat().st_size
        if offsets.dtype != np.int64 or offsets.shape != (count + 1,):
            raise ContextError(f"evidence offsets are {offsets.dtype} {offsets.shape}")
        if offsets[0] != 0 or offsets[-1] != size or bool((np.diff(offsets) < 0).any()):
            raise ContextError("evidence offsets do not cover the evidence in order")
        self._data = np.memmap(path / EVIDENCE, dtype=np.uint8, mode="r") if size else b""
        self._offsets: NDArray[np.int64] = offsets
        self.index = index
        self._rows: dict[str, list[int]] = {}
        for row, record in enumerate(index.rows):
            self._rows.setdefault(str(record[4]), []).append(row)
        self._commits = {str(c["source"]): str(c["commit"]) for c in index.manifest["corpus"]}
        self.graph = graph
        if graph is not None:
            try:
                check_revisions(graph, index.manifest["corpus"])
            except GraphError as error:
                raise ContextError(f"incompatible context graph: {error}") from error
            self._row_node = join_rows(graph, index.rows).row_node
            self._node_row = {int(n): r for r, n in enumerate(self._row_node.tolist()) if n >= 0}
            self._in_degree = degree(graph, "in")

    def evidence(self, row: int) -> Evidence:
        if not 0 <= row < len(self.index.rows):
            raise ContextError(f"row {row} is not in the index")
        start, end = int(self._offsets[row]), int(self._offsets[row + 1])
        try:
            module, doc, signature = json.loads(bytes(self._data[start:end]).decode())
        except (ValueError, UnicodeDecodeError) as error:
            raise ContextError(f"the evidence of row {row} is damaged") from error
        return Evidence(str(module), str(doc), str(signature))

    def rows(self, name: str, library: str | None = None) -> list[int]:
        found = self._rows.get(name, [])
        return [r for r in found if library is None or str(self.index.rows[r][0]) == library]

    def prerequisites(self, row: int, limit: int) -> list[int]:
        """Rows of what the declaration's statement names, most specific first: those
        fewest other declarations refer to. Only declarations of the same revision."""
        if self.graph is None or limit < 1:
            return []
        node = int(self._row_node[row])
        if node < 0:
            return []
        reached = neighbours(self.graph, [node], kinds=TYPE, direction="out")
        rows = [self._node_row[int(n)] for n in reached.tolist() if int(n) in self._node_row]
        rows = [r for r in rows if r != row]
        rows.sort(key=lambda r: (int(self._in_degree[int(self._row_node[r])]), r))
        return rows[:limit]

    def _entry(self, row: int) -> dict[str, Any]:
        kind, name = self.index.rows[row][3:5]
        ev = self.evidence(row)
        return {"name": name, "kind": kind, "signature": ev.signature, "module": ev.module}

    def packet(
        self,
        row: int,
        *,
        budget: int = DEFAULT_BUDGET,
        prerequisites: int = DEFAULT_PREREQUISITES,
    ) -> dict[str, Any]:
        if not 1 <= budget <= MAX_BUDGET:
            raise ContextError(f"budget must be between 1 and {MAX_BUDGET} bytes")
        if not 0 <= prerequisites <= MAX_PREREQUISITES:
            raise ContextError(f"prerequisites must be between 0 and {MAX_PREREQUISITES}")
        source, path, line, kind, name = self.index.rows[row]
        ev = self.evidence(row)
        packet: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "library": source,
            "signature": ev.signature,
            "module": ev.module,
            "import": f"import {ev.module}",
            "doc": ev.doc,
            "source": {"commit": self._commits.get(str(source)), "path": path, "line": line},
            "prerequisites": [],
            "omitted": {"prerequisites": 0, "doc": False},
        }
        packet["bytes"] = MAX_BUDGET
        if self.graph is not None:
            packet["graph"] = self.graph.digest
        if _size(packet) > budget and ev.doc:
            room = budget - (_size(packet) - len(json.dumps(ev.doc, ensure_ascii=False).encode()))
            packet["doc"] = _shorter_doc(ev.doc, room - 2)
            packet["omitted"]["doc"] = True
        wanted = self.prerequisites(row, prerequisites)
        seen = {ev.signature}
        for other in wanted:
            entry = self._entry(other)
            if entry["signature"] in seen:
                continue
            packet["prerequisites"].append(entry)
            if _size(packet) > budget:
                packet["prerequisites"].pop()
                packet["omitted"]["prerequisites"] = len(wanted) - len(packet["prerequisites"])
                break
            seen.add(entry["signature"])
        if _size(packet) > budget:
            # Legacy per-packet callers still receive the required complete statement.
            # Make the exception explicit; shared MCP responses use strict assemble().
            packet["budget_exceeded"] = True
        for _ in range(4):
            size = _size(packet)
            if packet["bytes"] == size:
                break
            packet["bytes"] = size
        return packet

    def packets(
        self,
        names: Sequence[str],
        *,
        library: str | None = None,
        budget: int = DEFAULT_BUDGET,
        prerequisites: int = DEFAULT_PREREQUISITES,
    ) -> list[dict[str, Any]]:
        """One packet per row of each name, in order; an unknown name gives none."""
        return [
            self.packet(row, budget=budget, prerequisites=prerequisites)
            for name in names
            for row in self.rows(name, library)
        ]


def assemble(
    engine: ContextEngine,
    rows: Sequence[int],
    *,
    budget: int = DEFAULT_BUDGET,
    prerequisites: int = DEFAULT_PREREQUISITES,
    measure: Callable[[dict[str, Any]], int] | None = None,
) -> dict[str, Any]:
    """Several declarations' evidence under one shared byte budget, in the order given.

    Each declaration's complete signature, module, import and source come first, in order;
    one whose signature cannot fit is named in ``unfit``, never shortened. ``measure``
    includes a caller's outer metadata in the same budget. If even the required metadata
    cannot fit, raise ContextError rather than silently exceed the budget. Then docstrings,
    whole or cut at a paragraph, in order. Then prerequisites, each held once in a shared
    table however many declarations name it, and never one of the declarations themselves.
    """
    if not 1 <= budget <= MAX_BUDGET:
        raise ContextError(f"budget must be between 1 and {MAX_BUDGET} bytes")
    if not 0 <= prerequisites <= MAX_PREREQUISITES:
        raise ContextError(f"prerequisites must be between 0 and {MAX_PREREQUISITES}")
    measure = _size if measure is None else measure
    document: dict[str, Any] = {
        "declarations": [],
        "prerequisites": {},
        "unfit": [],
        "omitted": {"docs": 0, "prerequisites": 0},
    }
    if engine.graph is not None:
        document["graph"] = engine.graph.digest
    document["bytes"] = MAX_BUDGET  # reserves the widest count until the end
    # Reserve every unfit identity before filling signatures, so a later omission
    # cannot push previously admitted evidence over budget.
    unique = list(dict.fromkeys(rows))
    rejected = {
        row: {
            "name": engine.index.rows[row][4],
            "signature_bytes": len(engine.evidence(row).signature.encode()),
        }
        for row in unique
    }
    document["unfit"] = list(rejected.values())
    if measure(document) > budget:
        raise ContextError(
            f"budget {budget} cannot hold required response metadata "
            f"({measure(document)} bytes); increase budget or request fewer hits"
        )
    seen: set[int] = set()
    kept: list[tuple[int, dict[str, Any], str]] = []
    for row in rows:
        if row in seen:
            continue
        seen.add(row)
        source, path, line, kind, name = engine.index.rows[row]
        ev = engine.evidence(row)
        entry: dict[str, Any] = {
            "name": name,
            "kind": kind,
            "library": source,
            "signature": ev.signature,
            "module": ev.module,
            "import": f"import {ev.module}",
            "doc": "",
            "source": {"commit": engine._commits.get(str(source)), "path": path, "line": line},
            "prerequisites": [],
        }
        document["unfit"] = [value for key, value in rejected.items() if key != row]
        document["declarations"].append(entry)
        if measure(document) > budget:
            document["declarations"].pop()
            document["unfit"] = list(rejected.values())
            continue
        del rejected[row]
        kept.append((row, entry, ev.doc))
    for _row, entry, doc in kept:
        if not doc:
            continue
        entry["doc"] = doc
        if measure(document) > budget:
            room = budget - (measure(document) - len(json.dumps(doc, ensure_ascii=False).encode()))
            entry["doc"] = _shorter_doc(doc, room - 2)
            document["omitted"]["docs"] += 1
    names = {str(entry["name"]) for _row, entry, _doc in kept}
    signatures = {str(entry["signature"]) for _row, entry, _doc in kept}
    table: dict[str, Any] = document["prerequisites"]
    wanted = [(entry, engine.prerequisites(row, prerequisites)) for row, entry, _doc in kept]
    full = False
    for entry, others in wanted:
        for other in others:
            other_name = str(engine.index.rows[other][4])
            if other_name in names:
                continue
            if other_name in table:
                entry["prerequisites"].append(other_name)
                if measure(document) > budget:
                    entry["prerequisites"].pop()
                    document["omitted"]["prerequisites"] += 1
                continue
            item = engine._entry(other)
            if full or item["signature"] in signatures:
                document["omitted"]["prerequisites"] += 1 if full else 0
                continue
            table[other_name] = {k: item[k] for k in ("kind", "signature", "module")}
            entry["prerequisites"].append(other_name)
            if measure(document) > budget:
                del table[other_name]
                entry["prerequisites"].pop()
                document["omitted"]["prerequisites"] += 1
                full = True
            else:
                signatures.add(str(item["signature"]))
    # Include the count field itself, and settle its decimal width exactly.
    for _ in range(4):
        size = measure(document)
        if document["bytes"] == size:
            break
        document["bytes"] = size
    if measure(document) > budget:
        raise ContextError("response metadata exceeds budget")
    return document
