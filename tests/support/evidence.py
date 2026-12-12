"""A copy of a test world's index with evidence, as a V2 index holds it."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import numpy as np

from physrag.dense.index import DenseIndex
from physrag.graph.city import open_bundle
from physrag.graph.store import Graph, build_graph, load_graph
from physrag.lookup.context import EVIDENCE, EVIDENCE_OFFSETS
from support.city import Library, declaration, write_bundle
from support.lookup import World

LONG_DOC = "First paragraph about the thing.\n\nSecond paragraph, " + "much longer " * 40


def with_evidence(world: World, root: Path) -> Path:
    """A copy of the world's index with evidence for every row."""
    path = root / "index"
    shutil.copytree(world.index, path)
    index = DenseIndex(path)
    offsets = np.zeros(len(index.rows) + 1, dtype=np.int64)
    with (path / EVIDENCE).open("wb") as handle:
        for row, (_source, file, _line, _kind, name) in enumerate(index.rows):
            module = str(file).removesuffix(".lean").replace("/", ".")
            doc = LONG_DOC if row == 0 else f"About {name}."
            signature = f"{name} {{A : Type}} (x : A) : x = x ∧ {'True ∧ ' * 30}True"
            text = json.dumps([module, doc, signature], ensure_ascii=False)
            offsets[row + 1] = offsets[row] + handle.write(text.encode())
    np.save(path / EVIDENCE_OFFSETS, offsets, allow_pickle=False)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    for name in (EVIDENCE, EVIDENCE_OFFSETS):
        manifest["files"][name] = "sha256:" + hashlib.sha256((path / name).read_bytes()).hexdigest()
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return path


def world_graph(world: World, root: Path, edges: list[tuple[str, str]]) -> Graph:
    """A graph of the world's index rows at the index's revisions, with TYPE edges."""
    index = DenseIndex(world.index)
    commits = {str(c["source"]): str(c["commit"]) for c in index.manifest["corpus"]}
    libraries = {
        source: Library(source, commit, f"https://example.invalid/{source}")
        for source, commit in commits.items()
    }
    source_of: dict[str, str] = {}
    for source, path, _line, _kind, name in index.rows:
        module = str(path).removesuffix(".lean").replace("/", ".")
        libraries[str(source)].add(module, declaration(str(name), module))
        source_of[str(name)] = str(source)
    for start, end in edges:
        libraries[source_of[start]].edge(start, end, "type")
    out = root / f"graph-{len(edges)}"
    build_graph(
        open_bundle(write_bundle(out / "bundle", *libraries.values())),
        out / "g",
        roots={},
        excludes={},
    )
    return load_graph(out / "g")
