"""A compact, read-only declaration graph: built from a City bundle, saved as checksummed
NumPy arrays, checked before use and walked within fixed bounds.

A node is one declaration in one Lean environment: the pair (environment, exact Lean name).
The same name in two environments is two nodes. In particular, Physlib refers to the Mathlib
it was built against, whose revision can differ from the Mathlib a bundle holds; those
references lead to nodes of Physlib's Mathlib, never to the bundle's Mathlib. Matching such
nodes to the bundle's Mathlib by name is a heuristic that callers must ask for and label
(:func:`same_name_map`).

Edges are direct references, from a declaration to what it names: in its type, in its proof,
or in another value. One edge stands for every kind of reference between the same two nodes,
as bits of :data:`TYPE`, :data:`PROOF` and :data:`VALUE`. Adjacency is kept both ways, in
compressed sparse row form, sorted by node, so every walk is deterministic.

Declarations of modules a source's registry entry excludes (Physlib Alpha's Tau Ceti folder)
are left out with every edge to or from them, so no walk passes through them.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

import numpy as np
import numpy.typing as npt

from physrag.graph.city import Bundle, CityError

KIND: Final = "physrag-declaration-graph"
VERSION: Final = 1
TYPE: Final = 1
PROOF: Final = 2
VALUE: Final = 4
ALL: Final = TYPE | PROOF | VALUE
REFERENCE_BITS: Final = {"type": TYPE, "proof": PROOF, "value": VALUE}

# Node flags.
OWNED: Final = 1
"""The declaration is in the bundle, with its metadata; otherwise only referred to."""
PRIVATE: Final = 2
GENERATED: Final = 4
"""City's indicator: no exact source range, or a Lean internal name."""
OUTSIDE_ROOTS: Final = 8
"""Declared in a module outside the source's registered roots."""
DOCSTRING: Final = 16
STATEMENT: Final = 32

ARRAYS: Final = (
    "out_indptr",
    "out_indices",
    "out_kinds",
    "in_indptr",
    "in_indices",
    "in_kinds",
    "node_env",
    "node_flags",
    "node_kind",
    "node_module",
    "node_namespace",
    "node_line",
    "import_indptr",
    "import_indices",
)
TEXTS: Final = ("names.txt", "modules.txt", "module_paths.txt", "namespaces.txt", "kinds.txt")
MAX_MANIFEST_BYTES: Final = 1 << 20
MAX_NAME_BYTES: Final = 4096


class GraphError(ValueError):
    """A graph that cannot be built, or a saved graph that fails its checks."""


IntArray = npt.NDArray[np.int64]


@dataclass(frozen=True)
class Environment:
    """A Lean environment the graph's nodes belong to."""

    source: str | None
    revision: str | None
    environment_id: str | None
    role: str
    """``library`` for a library of the bundle, ``dependency`` for a package one of them was
    built against, ``unknown`` for targets whose owner City could not identify."""
    referenced_by: str | None = None

    def json(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "revision": self.revision,
            "environmentId": self.environment_id,
            "role": self.role,
            "referencedBy": self.referenced_by,
        }


@dataclass
class _Table:
    """Strings to dense integer codes, in first-seen order."""

    codes: dict[str, int] = field(default_factory=dict)
    values: list[str] = field(default_factory=list)

    def code(self, value: str) -> int:
        found = self.codes.get(value)
        if found is None:
            found = len(self.values)
            self.codes[value] = found
            self.values.append(value)
        return found


def _module_excluded(module: str, prefixes: Sequence[str]) -> bool:
    return any(module == prefix or module.startswith(prefix + ".") for prefix in prefixes)


def _text(value: object, what: str) -> str:
    if not isinstance(value, str) or not value or "\n" in value:
        raise GraphError(f"invalid {what}: {str(value)[:80]!r}")
    if len(value.encode("utf-8")) > MAX_NAME_BYTES:
        raise GraphError(f"{what} longer than {MAX_NAME_BYTES} bytes")
    return value


class _Builder:
    def __init__(self) -> None:
        self.environments: list[Environment] = []
        self.env_codes: dict[tuple[str | None, str | None, str | None, str | None], int] = {}
        self.nodes: dict[tuple[int, str], int] = {}
        self.names: list[str] = []
        self.env = bytearray()
        self.flags = bytearray()
        self.kind: list[int] = []
        self.module: list[int] = []
        self.namespace: list[int] = []
        self.line: list[int] = []
        self.modules = _Table()
        self.module_paths: dict[int, str] = {}
        self.namespaces = _Table()
        self.kinds = _Table()
        self.src: list[int] = []
        self.dst: list[int] = []
        self.bits = bytearray()
        self.excluded: set[tuple[int, str]] = set()
        """(environment, name) of every declaration of an excluded module."""

    def environment(self, env: Environment) -> int:
        key = (env.source, env.revision, env.environment_id, env.referenced_by)
        found = self.env_codes.get(key)
        if found is None:
            if len(self.environments) >= 255:
                raise GraphError("more than 255 environments")
            found = len(self.environments)
            self.env_codes[key] = found
            self.environments.append(env)
        return found

    def node(self, env: int, name: str) -> int:
        key = (env, name)
        found = self.nodes.get(key)
        if found is None:
            found = len(self.names)
            self.nodes[key] = found
            self.names.append(name)
            self.env.append(env)
            self.flags.append(0)
            self.kind.append(-1)
            self.module.append(-1)
            self.namespace.append(-1)
            self.line.append(-1)
        return found


@dataclass(frozen=True)
class BuildReport:
    """What a build kept and left out, by library."""

    libraries: Mapping[str, Mapping[str, int]]
    seconds: float


def build_graph(
    bundle: Bundle,
    out: Path,
    *,
    roots: Mapping[str, Sequence[str]],
    excludes: Mapping[str, Sequence[str]],
) -> BuildReport:
    """Stream every shard of the bundle into a graph and save it to ``out``, which must not
    exist. ``roots`` and ``excludes`` are each source's registered root modules and excluded
    module prefixes."""
    if out.exists():
        raise GraphError(f"{out.as_posix()} already exists")
    started = time.perf_counter()
    b = _Builder()
    summary: dict[str, dict[str, int]] = {}
    for library in bundle.libraries:
        own = b.environment(
            Environment(library.source, library.revision, library.environment_id, "library")
        )
        excluded = tuple(excludes.get(library.source, ()))
        own_roots = tuple(roots.get(library.source, ()))
        counts = dict.fromkeys(
            (
                "declarations",
                "excludedDeclarations",
                "references",
                "excludedReferences",
                "selfReferences",
            ),
            0,
        )
        excluded_names: set[str] = set()
        try:
            for shard in bundle.shards(library):
                _declarations(b, shard, own, excluded, own_roots, counts, excluded_names)
                _references(b, shard, library.source, own, excluded, counts, excluded_names)
        except (KeyError, TypeError) as error:
            raise GraphError(f"{library.source}: malformed shard: {error}") from None
        except CityError:
            raise
        except Exception as error:
            if type(error).__name__ == "ArtifactError":
                raise GraphError(f"{library.source}: {error}") from None
            raise
        summary[library.source] = counts
    _drop_excluded(b, summary)
    imports = _module_imports(bundle, b)
    _save(bundle, b, imports, out, summary, time.perf_counter() - started)
    return BuildReport(summary, round(time.perf_counter() - started, 1))


def _declarations(
    b: _Builder,
    shard: Mapping[str, Any],
    own: int,
    excluded: Sequence[str],
    roots: Sequence[str],
    counts: dict[str, int],
    excluded_names: set[str],
) -> None:
    for d in shard["declarations"]:
        name = _text(d["id"], "declaration name")
        module = _text(d["module"], "module")
        if _module_excluded(module, excluded):
            counts["excludedDeclarations"] += 1
            excluded_names.add(name)
            b.excluded.add((own, name))
            continue
        node = b.node(own, name)
        flags = OWNED
        flags |= PRIVATE if d["private"] is True else 0
        flags |= GENERATED if d["generated"] is True else 0
        flags |= 0 if _module_excluded(module, roots) else OUTSIDE_ROOTS
        flags |= DOCSTRING if d.get("docstring") else 0
        flags |= STATEMENT if d.get("statement") else 0
        b.flags[node] = flags
        b.module[node] = b.modules.code(module)
        b.module_paths.setdefault(b.module[node], _text(d["path"], "path"))
        namespace = d.get("namespace")
        if isinstance(namespace, str) and namespace and "\n" not in namespace:
            b.namespace[node] = b.namespaces.code(namespace)
        kind = d.get("upstreamKind") or d.get("kind")
        b.kind[node] = b.kinds.code(_text(kind, "declaration kind"))
        source_range = d.get("sourceRange")
        if isinstance(source_range, dict) and isinstance(source_range.get("line"), int):
            b.line[node] = int(source_range["line"])
        counts["declarations"] += 1


def _references(
    b: _Builder,
    shard: Mapping[str, Any],
    source: str,
    own: int,
    excluded: Sequence[str],
    counts: dict[str, int],
    excluded_names: set[str],
) -> None:
    dependency_env: dict[tuple[object, object, object], int] = {}
    for e in shard["dependencies"]:
        bit = REFERENCE_BITS.get(e["referenceKind"])
        if bit is None:
            raise GraphError(f"unknown reference kind {str(e['referenceKind'])[:40]!r}")
        name_from = _text(e["from"], "declaration name")
        name_to = _text(e["to"], "declaration name")
        scope = e["targetScope"]
        target_module = e.get("targetModule")
        if name_from in excluded_names or (
            scope == "internal"
            and (
                name_to in excluded_names
                or (isinstance(target_module, str) and _module_excluded(target_module, excluded))
            )
        ):
            counts["excludedReferences"] += 1
            continue
        if scope == "internal":
            env = own
        else:
            key = (e.get("targetSource"), e.get("targetRevision"), e.get("targetEnvironmentId"))
            env_found = dependency_env.get(key)
            if env_found is None:
                target_source = e.get("targetSource")
                env_found = b.environment(
                    Environment(
                        str(target_source) if target_source else None,
                        str(e["targetRevision"]) if e.get("targetRevision") else None,
                        str(e["targetEnvironmentId"]) if e.get("targetEnvironmentId") else None,
                        "dependency" if target_source else "unknown",
                        source,
                    )
                )
                dependency_env[key] = env_found
            env = env_found
        a = b.node(own, name_from)
        z = b.node(env, name_to)
        if b.module[z] == -1 and isinstance(target_module, str) and target_module:
            b.module[z] = b.modules.code(_text(target_module, "module"))
        if a == z:
            counts["selfReferences"] += 1
        b.src.append(a)
        b.dst.append(z)
        b.bits.append(bit)
        counts["references"] += 1


def _drop_excluded(b: _Builder, summary: dict[str, dict[str, int]]) -> None:
    """Remove the nodes of excluded declarations that a reference reached before their
    declaration was read, with every edge to them, and renumber the rest."""
    dropped = [b.nodes[key] for key in b.excluded if key in b.nodes]
    if not dropped:
        return
    keep = np.ones(len(b.names), dtype=bool)
    keep[dropped] = False
    src = np.asarray(b.src, dtype=np.int64)
    dst = np.asarray(b.dst, dtype=np.int64)
    kept_edges = keep[src] & keep[dst]
    env = np.frombuffer(bytes(b.env), dtype=np.uint8)
    for code, environment in enumerate(b.environments):
        if environment.role == "library" and environment.source in summary:
            lost = int(((env[src] == code) & ~kept_edges).sum())
            summary[environment.source]["excludedReferences"] += lost
            summary[environment.source]["references"] -= lost
    renumber = np.cumsum(keep) - 1
    b.src = renumber[src[kept_edges]].tolist()
    b.dst = renumber[dst[kept_edges]].tolist()
    b.bits = bytearray(np.frombuffer(bytes(b.bits), dtype=np.uint8)[kept_edges].tobytes())
    survivors = np.flatnonzero(keep).tolist()
    b.names = [b.names[i] for i in survivors]
    b.env = bytearray(bytes(b.env[i] for i in survivors))
    b.flags = bytearray(bytes(b.flags[i] for i in survivors))
    b.kind = [b.kind[i] for i in survivors]
    b.module = [b.module[i] for i in survivors]
    b.namespace = [b.namespace[i] for i in survivors]
    b.line = [b.line[i] for i in survivors]
    b.nodes = {(b.env[i], name): i for i, name in enumerate(b.names)}


def _module_imports(bundle: Bundle, b: _Builder) -> list[tuple[int, int]]:
    """Source-scanned module imports, from each library's ``modules.json``: what a module
    makes available, not what its declarations use."""
    pairs: list[tuple[int, int]] = []
    for library in bundle.libraries:
        path = library.manifest.parent / "modules.json"
        if not path.is_file():
            raise GraphError(f"{library.source}: modules.json is missing")
        if path.stat().st_size > 256 << 20:
            raise GraphError(f"{library.source}: modules.json is too large")
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            modules = document["modules"]
            for module in modules:
                name = _text(module["id"], "module")
                for imported in module.get("imports", ()):
                    target = _text(imported["module"], "module")
                    pairs.append((b.modules.code(name), b.modules.code(target)))
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as error:
            raise GraphError(f"{library.source}: malformed modules.json: {error}") from None
    return sorted(set(pairs))


def _csr(
    n: int, a: IntArray, z: IntArray, bits: npt.NDArray[np.uint8]
) -> tuple[IntArray, npt.NDArray[np.int32], npt.NDArray[np.uint8]]:
    order = np.lexsort((z, a))
    indptr = np.zeros(n + 1, dtype=np.int64)
    np.cumsum(np.bincount(a, minlength=n), out=indptr[1:])
    return indptr, z[order].astype(np.int32), bits[order]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _save(
    bundle: Bundle,
    b: _Builder,
    imports: list[tuple[int, int]],
    out: Path,
    summary: Mapping[str, Mapping[str, int]],
    seconds: float,
) -> None:
    n = len(b.names)
    if n >= 2**31 - 1:
        raise GraphError("too many nodes")
    # One edge per (from, to): the union of its reference kinds.
    src = np.asarray(b.src, dtype=np.int64)
    dst = np.asarray(b.dst, dtype=np.int64)
    bits = np.frombuffer(bytes(b.bits), dtype=np.uint8)
    key = src * n + dst
    order = np.argsort(key, kind="stable")
    key, bits = key[order], bits[order]
    starts = np.flatnonzero(np.r_[True, key[1:] != key[:-1]]) if len(key) else np.empty(0, int)
    merged = np.bitwise_or.reduceat(bits, starts) if len(key) else bits
    key = key[starts] if len(key) else key
    a, z = key // n, key % n
    out_csr = _csr(n, a, z, merged)
    in_csr = _csr(n, z, a, merged)
    imp = np.asarray(imports, dtype=np.int64).reshape(-1, 2)
    imp_indptr = np.zeros(len(b.modules.values) + 1, dtype=np.int64)
    np.cumsum(np.bincount(imp[:, 0], minlength=len(b.modules.values)), out=imp_indptr[1:])
    arrays: dict[str, npt.NDArray[Any]] = {
        "out_indptr": out_csr[0],
        "out_indices": out_csr[1],
        "out_kinds": out_csr[2],
        "in_indptr": in_csr[0],
        "in_indices": in_csr[1],
        "in_kinds": in_csr[2],
        "node_env": np.frombuffer(bytes(b.env), dtype=np.uint8),
        "node_flags": np.frombuffer(bytes(b.flags), dtype=np.uint8),
        "node_kind": np.asarray(b.kind, dtype=np.int16),
        "node_module": np.asarray(b.module, dtype=np.int32),
        "node_namespace": np.asarray(b.namespace, dtype=np.int32),
        "node_line": np.asarray(b.line, dtype=np.int32),
        "import_indptr": imp_indptr,
        "import_indices": imp[:, 1].astype(np.int32),
    }
    staging = out.with_name(out.name + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for name, array in arrays.items():
        np.save(staging / f"{name}.npy", array, allow_pickle=False)
    texts = {
        "names.txt": b.names,
        "modules.txt": b.modules.values,
        "module_paths.txt": [b.module_paths.get(code, "") for code in range(len(b.modules.values))],
        "namespaces.txt": b.namespaces.values,
        "kinds.txt": b.kinds.values,
    }
    for name, values in texts.items():
        (staging / name).write_bytes("\n".join(values).encode("utf-8"))
    files = {path.name: _sha256(path) for path in sorted(staging.iterdir())}
    core: dict[str, Any] = {
        "kind": KIND,
        "version": VERSION,
        "bundle": {"sha256": bundle.sha256, "compatibility": bundle.mode},
        "libraries": {
            library.source: {
                "revision": library.revision,
                "environmentId": library.environment_id,
                "toolchain": library.toolchain,
                "manifestSha256": library.manifest_sha256,
                "dependencyMathlib": library.dependency_mathlib,
                **summary[library.source],
            }
            for library in bundle.libraries
        },
        "environments": [env.json() for env in b.environments],
        "counts": {
            "nodes": n,
            "edges": len(merged),
            "references": len(src),
            "modules": len(b.modules.values),
            "moduleImports": len(imports),
        },
        "files": files,
    }
    manifest = {
        **core,
        "digest": "sha256:" + hashlib.sha256(_canonical(core)).hexdigest(),
        "build": {"seconds": round(seconds, 1)},
    }
    (staging / "manifest.json").write_text(
        json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    staging.replace(out)


@dataclass(frozen=True)
class Graph:
    """A saved graph, checked and opened. Arrays are read-only."""

    path: Path
    manifest: Mapping[str, Any]
    arrays: Mapping[str, npt.NDArray[Any]]
    names: tuple[str, ...]
    modules: tuple[str, ...]
    module_paths: tuple[str, ...]
    """Each module's source path, or an empty string if no declaration of it is held."""
    namespaces: tuple[str, ...]
    kinds: tuple[str, ...]

    @property
    def digest(self) -> str:
        return str(self.manifest["digest"])

    @property
    def size(self) -> int:
        return len(self.names)

    @property
    def environments(self) -> list[Mapping[str, Any]]:
        return list(self.manifest["environments"])

    def library_environment(self, source: str) -> int:
        """The environment of a library the bundle holds."""
        for code, env in enumerate(self.environments):
            if env["role"] == "library" and env["source"] == source:
                return code
        raise GraphError(f"the graph holds no library {source!r}")

    def node_index(self) -> dict[tuple[int, str], int]:
        """(environment, exact name) to node, for the nodes the bundle declares."""
        env = self.arrays["node_env"]
        owned = (self.arrays["node_flags"] & OWNED) > 0
        return {(int(env[node]), self.names[node]): node for node in np.flatnonzero(owned).tolist()}

    def bytes_on_disk(self) -> int:
        return sum((self.path / name).stat().st_size for name in self.manifest["files"])


def load_graph(path: Path, *, verify: bool = True) -> Graph:
    """Open a saved graph. With ``verify``, every file's SHA-256 is checked against the
    manifest and the manifest against its digest first; the arrays' shapes and ranges are
    always checked, so a graph that fails is never used."""
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file():
        raise GraphError(f"no graph at {path.as_posix()}")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise GraphError("manifest.json is too large")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GraphError(f"manifest.json is not JSON: {error}") from None
    if not isinstance(manifest, dict):
        raise GraphError("manifest.json is not an object")
    if manifest.get("kind") != KIND or manifest.get("version") != VERSION:
        raise GraphError(f"not a version {VERSION} {KIND}")
    files = manifest.get("files")
    expected = {f"{name}.npy" for name in ARRAYS} | set(TEXTS)
    if not isinstance(files, dict) or set(files) != expected:
        raise GraphError("manifest.json does not list the graph's files")
    if verify:
        core = {key: value for key, value in manifest.items() if key not in ("digest", "build")}
        digest = "sha256:" + hashlib.sha256(_canonical(core)).hexdigest()
        if manifest.get("digest") != digest:
            raise GraphError("manifest.json does not match its digest")
        for name, sha256 in files.items():
            if _sha256(path / name) != sha256:
                raise GraphError(f"{name} does not match its SHA-256")
    try:
        arrays = {
            name: np.load(path / f"{name}.npy", mmap_mode="r", allow_pickle=False)
            for name in ARRAYS
        }
    except (OSError, ValueError) as error:
        raise GraphError(f"cannot read the arrays: {error}") from None
    texts = {name: tuple(_lines(path / name)) for name in TEXTS}
    graph = Graph(
        path,
        manifest,
        arrays,
        texts["names.txt"],
        texts["modules.txt"],
        texts["module_paths.txt"],
        texts["namespaces.txt"],
        texts["kinds.txt"],
    )
    _check_shapes(graph)
    return graph


def _lines(path: Path) -> list[str]:
    data = path.read_bytes()
    return data.decode("utf-8").split("\n") if data else []


def _check_shapes(graph: Graph) -> None:
    a = graph.arrays
    n = graph.size
    counts = graph.manifest.get("counts", {})
    if counts.get("nodes") != n:
        raise GraphError("the node count does not match names.txt")
    for name in ("node_env", "node_flags", "node_kind", "node_module", "node_namespace"):
        if a[name].shape != (n,):
            raise GraphError(f"{name} has the wrong length")
    if a["node_line"].shape != (n,):
        raise GraphError("node_line has the wrong length")
    for side in ("out", "in"):
        indptr, indices, kinds = (a[f"{side}_{part}"] for part in ("indptr", "indices", "kinds"))
        if indptr.shape != (n + 1,) or int(indptr[0]) != 0 or int(indptr[-1]) != len(indices):
            raise GraphError(f"{side}_indptr is inconsistent")
        if len(indices) != counts.get("edges") or kinds.shape != indices.shape:
            raise GraphError(f"{side} adjacency does not match the edge count")
        if np.any(np.diff(indptr) < 0):
            raise GraphError(f"{side}_indptr is not monotone")
        if len(indices) and (int(indices.min()) < 0 or int(indices.max()) >= n):
            raise GraphError(f"{side}_indices points outside the graph")
        if len(kinds) and (int(kinds.min()) < 1 or int(kinds.max()) > ALL):
            raise GraphError(f"{side}_kinds holds an unknown reference kind")
    if len(a["node_env"]) and int(a["node_env"].max()) >= len(graph.environments):
        raise GraphError("node_env names an unknown environment")
    for name, table in (
        ("node_module", graph.modules),
        ("node_namespace", graph.namespaces),
        ("node_kind", graph.kinds),
    ):
        values = a[name]
        if len(values) and (int(values.min()) < -1 or int(values.max()) >= len(table)):
            raise GraphError(f"{name} points outside its table")
    m = len(graph.modules)
    if len(graph.module_paths) != m:
        raise GraphError("module_paths.txt does not match modules.txt")
    if a["import_indptr"].shape != (m + 1,) or int(a["import_indptr"][-1]) != len(
        a["import_indices"]
    ):
        raise GraphError("the module imports are inconsistent")
    if len(a["import_indices"]) and int(a["import_indices"].max()) >= m:
        raise GraphError("a module import points outside modules.txt")


def neighbours(graph: Graph, nodes: Iterable[int], *, kinds: int, direction: str) -> IntArray:
    """The sorted, distinct neighbours of ``nodes`` along edges with any of the ``kinds``
    bits: what they refer to (``out``) or what refers to them (``in``)."""
    if direction not in ("out", "in"):
        raise ValueError("direction is out or in")
    a = graph.arrays
    indptr, indices, bits = (a[f"{direction}_{part}"] for part in ("indptr", "indices", "kinds"))
    seeds = np.unique(np.fromiter(nodes, dtype=np.int64))
    if len(seeds) == 0:
        return np.empty(0, dtype=np.int64)
    starts, ends = indptr[seeds], indptr[seeds + 1]
    lengths = ends - starts
    total = int(lengths.sum())
    if total == 0:
        return np.empty(0, dtype=np.int64)
    shift = starts - np.concatenate(([0], np.cumsum(lengths)[:-1]))
    positions = np.arange(total, dtype=np.int64) + np.repeat(shift, lengths)
    keep = (bits[positions] & kinds) > 0
    return cast(IntArray, np.unique(indices[positions[keep]].astype(np.int64)))


def degree(graph: Graph, direction: str) -> IntArray:
    return cast(IntArray, np.diff(graph.arrays[f"{direction}_indptr"]))


@dataclass(frozen=True)
class Walk:
    """Nodes reached from seeds, each with its first depth; seeds have depth 0."""

    nodes: IntArray
    depth: npt.NDArray[np.int8]
    truncated: bool


def walk(
    graph: Graph,
    seeds: Iterable[int],
    relations: Sequence[tuple[int, str]],
    *,
    depth: int,
    max_nodes: int,
    max_degree: int | None = None,
    through: npt.NDArray[np.bool_] | None = None,
) -> Walk:
    """Breadth-first walk from ``seeds`` along ``relations`` (pairs of kind bits and
    direction), at most ``depth`` steps and ``max_nodes`` nodes. A node whose degree in a
    direction exceeds ``max_degree`` is not expanded in that direction. With ``through``, only
    nodes it marks are expanded beyond the first step. Nodes found at the same depth are taken
    in node order, so a truncated walk is the same on every run."""
    if depth < 0 or max_nodes < 1:
        raise ValueError("depth must be at least 0 and max_nodes at least 1")
    start = np.unique(np.fromiter(seeds, dtype=np.int64))[:max_nodes]
    seen = {int(node): 0 for node in start}
    frontier = start
    truncated = False
    for step in range(1, depth + 1):
        if through is not None and step > 1:
            frontier = frontier[through[frontier]]
        found = []
        for kinds, direction in relations:
            sources = frontier
            if max_degree is not None:
                sources = sources[degree(graph, direction)[sources] <= max_degree]
            found.append(neighbours(graph, sources.tolist(), kinds=kinds, direction=direction))
        new = [int(node) for node in np.unique(np.concatenate(found)) if int(node) not in seen]
        room = max_nodes - len(seen)
        if len(new) > room:
            new, truncated = new[:room], True
        for node in new:
            seen[node] = step
        frontier = np.asarray(new, dtype=np.int64)
        if truncated or len(frontier) == 0:
            break
    nodes = np.fromiter(seen, dtype=np.int64)
    depths = np.fromiter(seen.values(), dtype=np.int8)
    return Walk(nodes, depths, truncated)


def same_name_map(graph: Graph, *, source: str, into: str) -> dict[int, int]:
    """A heuristic, never an identity: nodes of ``source``'s dependency on ``into`` (another
    revision of it) matched to nodes of the library ``into`` with exactly the same name."""
    target_env = graph.library_environment(into)
    index = graph.node_index()
    env = graph.arrays["node_env"]
    found: dict[int, int] = {}
    for code, environment in enumerate(graph.environments):
        if environment["role"] != "dependency" or environment["source"] != into:
            continue
        if environment["referencedBy"] != source:
            continue
        for node in np.flatnonzero(env == code).tolist():
            target = index.get((target_env, graph.names[node]))
            if target is not None:
                found[node] = target
    return found
