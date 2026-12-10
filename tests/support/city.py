"""Small Physlib City graph bundles for the graph tests, in City's format, read by City's own
reader: ``tests/fixtures/city/physrag_artifacts.py.txt`` is a byte-for-byte copy of
``tools/physrag_artifacts.py`` from Sudo-RR/Physlib-knowledge-graph at commit 96f955ea012f
(Apache-2.0), the version :data:`physrag.graph.city.REVIEWED_READERS` names."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

READER = Path(__file__).parent.parent / "fixtures" / "city" / "physrag_artifacts.py.txt"
TOOLCHAIN = "leanprover/lean4:v4.36.0"


def environment(
    repository: str, revision: str, deps: Sequence[Mapping[str, str]] = ()
) -> dict[str, Any]:
    closure = {
        "version": 1,
        "repository": repository,
        "revision": revision,
        "toolchain": TOOLCHAIN,
        "dependencies": sorted(
            ({key: dep[key] for key in ("name", "repository", "revision")} for dep in deps),
            key=lambda dep: dep["name"],
        ),
    }
    canonical = json.dumps(closure, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    identity = "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
    return {
        "id": identity,
        "repository": repository,
        "revision": revision,
        "toolchain": TOOLCHAIN,
        "lakeManifestSha256": None,
        "dependencies": [{**dep, "inherited": False} for dep in deps],
    }


def declaration(
    name: str,
    module: str,
    *,
    kind: str = "theorem",
    private: bool = False,
    generated: bool = False,
    docstring: str | None = None,
    line: int | None = 3,
) -> dict[str, Any]:
    return {
        "id": name,
        "module": module,
        "path": module.replace(".", "/") + ".lean",
        "directory": module.split(".")[0],
        "namespace": name.rsplit(".", 1)[0] if "." in name else "",
        "kind": kind,
        "upstreamKind": kind,
        "statement": f"{name} : Prop",
        "docstring": docstring,
        "private": private,
        "generated": generated,
        "generatedIndicatorMethod": "exact-range-or-internal-user-name",
        "sourceRange": None if line is None else {"line": line, "column": 0},
        "valueAvailable": True,
    }


@dataclass
class Library:
    source: str
    revision: str
    repository: str
    modules: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """Module to its declarations; one shard per module."""
    edges: list[dict[str, Any]] = field(default_factory=list)
    imports: dict[str, list[str]] = field(default_factory=dict)
    dependencies: list[dict[str, str]] = field(default_factory=list)

    @property
    def env(self) -> dict[str, Any]:
        return environment(self.repository, self.revision, self.dependencies)

    def add(self, module: str, *declarations: dict[str, Any]) -> None:
        self.modules.setdefault(module, []).extend(declarations)

    def edge(self, start: str, end: str, kind: str = "type", **target: Any) -> None:
        """An internal reference unless ``target`` says otherwise."""
        record = {
            "from": start,
            "to": end,
            "kind": {"type": "statement", "proof": "proof", "value": "unspecified"}[kind],
            "referenceKind": kind,
            "targetScope": "internal",
            "targetResolved": True,
            "targetModule": None,
            "targetSource": self.source,
            "targetRevision": self.revision,
            "targetEnvironmentId": self.env["id"],
        }
        record.update(target)
        self.edges.append(record)


def write_library(root: Path, library: Library) -> tuple[Path, str]:
    """Write a library's directory under ``root``: manifest, shards, modules.json and the
    reader. Returns the manifest's path and SHA-256."""
    directory = root / f"{library.source}-{library.revision}"
    (directory / "declarations.json.shards").mkdir(parents=True)
    (directory / "sdk").mkdir()
    (directory / "sdk" / "physrag_artifacts.py").write_bytes(READER.read_bytes())
    env = library.env
    source = {
        "sourceId": library.source,
        "repository": library.repository,
        "revision": library.revision,
        "toolchain": TOOLCHAIN,
        "extractor": {"name": "test", "version": 1},
        "extractorSha256": "0" * 64,
        "adapterSha256": "0" * 64,
        "environmentAdapterSha256": "0" * 64,
        "buildVerified": True,
        "contract": {"id": "city-declaration-graph", "version": 1},
        "environment": env,
        "environmentId": env["id"],
        "dependencyMathlib": None,
    }
    if library.dependencies:
        dep = library.dependencies[0]
        source["dependencyMathlib"] = {
            **dep,
            "inherited": False,
            "environmentId": environment(dep["repository"], dep["revision"])["id"],
        }
    shards, coverage, total_edges = [], [], 0
    for module, declarations in sorted(library.modules.items()):
        names = {d["id"] for d in declarations}
        edges = [e for e in library.edges if e["from"] in names]
        part = {
            "schemaVersion": 1,
            "source": source,
            "coverage": [{"module": module, "status": "complete"}],
            "declarations": declarations,
            "dependencies": edges,
        }
        data = json.dumps(part, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        path = f"declarations.json.shards/{digest}.json"
        (directory / path).write_bytes(data)
        shards.append(
            {
                "path": path,
                "sha256": digest,
                "bytes": len(data),
                "modules": 1,
                "declarations": len(declarations),
                "dependencies": len(edges),
            }
        )
        coverage.append({"module": module, "status": "complete"})
        total_edges += len(edges)
    manifest = {
        "schemaVersion": 1,
        "kind": "mathlib-declaration-manifest",
        "source": source,
        "coverage": coverage,
        "counts": {
            "declarations": sum(len(d) for d in library.modules.values()),
            "dependencies": total_edges,
        },
        "shards": shards,
    }
    data = json.dumps(manifest).encode("utf-8")
    (directory / "declarations.json").write_bytes(data)
    modules = {
        "schemaVersion": 1,
        "modules": [
            {"id": module, "imports": [{"module": m} for m in library.imports.get(module, [])]}
            for module in sorted(library.modules)
        ],
    }
    (directory / "modules.json").write_text(json.dumps(modules), encoding="utf-8")
    return directory / "declarations.json", hashlib.sha256(data).hexdigest()


def write_bundle(root: Path, *libraries: Library) -> Path:
    """Write a bundle of ``libraries`` under ``root`` and return its bundle.json."""
    root.mkdir(parents=True, exist_ok=True)
    entries = {}
    for library in libraries:
        manifest, digest = write_library(root, library)
        entries[library.source] = {
            "schemaVersion": 1,
            "sourceId": library.source,
            "revision": library.revision,
            "toolchain": TOOLCHAIN,
            "environmentId": library.env["id"],
            "manifest": manifest.relative_to(root).as_posix(),
            "sha256": digest,
        }
    bundle = {
        "kind": "city-graph-bundle",
        "schemaVersion": 1,
        "compatibility": {"mode": "independent", "reason": "test"},
        "libraries": entries,
    }
    path = root / "bundle.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    return path


MATHLIB_REV = "b" * 40
PHYSLIB_REV = "a" * 40
DEPENDENCY_REV = "c" * 40
MATHLIB_URL = "https://github.com/leanprover-community/mathlib4"


def sample_libraries() -> tuple[Library, Library]:
    """Mathlib with a small chain and a hub; Physlib with a Tau Ceti module, a private helper
    and references into the Mathlib it was built against (another revision)."""
    mathlib = Library("mathlib", MATHLIB_REV, MATHLIB_URL)
    mathlib.add(
        "Mathlib.Algebra.Group",
        declaration("Group", "Mathlib.Algebra.Group", kind="inductive", docstring="A group."),
        declaration("Group.mul_one", "Mathlib.Algebra.Group"),
        declaration("Group.one_mul", "Mathlib.Algebra.Group"),
    )
    mathlib.add(
        "Mathlib.Algebra.Ring",
        declaration("Ring", "Mathlib.Algebra.Ring", kind="inductive"),
        declaration("Ring.add_comm", "Mathlib.Algebra.Ring"),
        declaration(
            "_private.Mathlib.Algebra.Ring.0.Ring.aux",
            "Mathlib.Algebra.Ring",
            private=True,
            generated=True,
            line=None,
        ),
    )
    mathlib.imports["Mathlib.Algebra.Ring"] = ["Mathlib.Algebra.Group", "Init.Core"]
    mathlib.edge("Group.mul_one", "Group", "type")
    mathlib.edge("Group.mul_one", "Group", "proof")
    mathlib.edge("Group.one_mul", "Group", "type")
    mathlib.edge("Group.one_mul", "Group.mul_one", "proof")
    mathlib.edge("Ring", "Group", "value")
    mathlib.edge("Ring.add_comm", "Ring", "type")
    mathlib.edge("Ring.add_comm", "_private.Mathlib.Algebra.Ring.0.Ring.aux", "proof")
    mathlib.edge("_private.Mathlib.Algebra.Ring.0.Ring.aux", "Group.one_mul", "proof")
    mathlib.edge(
        "Group.mul_one",
        "Eq",
        "type",
        targetScope="external",
        targetModule="Init.Prelude",
        targetSource=None,
        targetRevision=None,
        targetEnvironmentId=None,
    )
    physlib = Library(
        "physlib",
        PHYSLIB_REV,
        "https://github.com/leanprover-community/physlib",
        dependencies=[{"name": "mathlib", "repository": MATHLIB_URL, "revision": DEPENDENCY_REV}],
    )
    dependency_env = environment(MATHLIB_URL, DEPENDENCY_REV)["id"]
    physlib.add(
        "Physlib.Mechanics",
        declaration("Mechanics.energy", "Physlib.Mechanics", kind="definition"),
        declaration("Mechanics.energy_nonneg", "Physlib.Mechanics"),
    )
    physlib.add(
        "PhyslibAlpha.Mathematics.TauCeti.Thing",
        declaration("TauCeti.thing", "PhyslibAlpha.Mathematics.TauCeti.Thing"),
    )
    physlib.add("Scripts.Tool", declaration("Tool.run", "Scripts.Tool", kind="definition"))
    physlib.edge("Mechanics.energy_nonneg", "Mechanics.energy", "type")
    physlib.edge("Mechanics.energy_nonneg", "TauCeti.thing", "proof")
    physlib.edge("TauCeti.thing", "Mechanics.energy", "type")
    physlib.edge(
        "Mechanics.energy",
        "Ring",
        "type",
        targetScope="external",
        targetModule="Mathlib.Algebra.Ring",
        targetSource="mathlib",
        targetRevision=DEPENDENCY_REV,
        targetEnvironmentId=dependency_env,
    )
    physlib.edge(
        "Mechanics.energy",
        "Ring.only_in_dependency",
        "value",
        targetScope="external",
        targetModule="Mathlib.Algebra.Ring",
        targetSource="mathlib",
        targetRevision=DEPENDENCY_REV,
        targetEnvironmentId=dependency_env,
    )
    return mathlib, physlib


ROOTS = {"mathlib": ("Mathlib",), "physlib": ("Physlib", "PhyslibAlpha", "QuantumInfo")}
EXCLUDES = {"physlib": ("PhyslibAlpha.Mathematics.TauCeti",)}
