"""Offline City graph reader. Standard library only; no server, embeddings or graph database.

iter_shards validates and retains one bounded shard at a time. Exhaust it to verify totals.
Identifiers are exact Lean names; consumers choose their own compact adjacency representation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Iterator

CONTRACT = {"id": "city-declaration-graph", "version": 1}
MAX_MANIFEST_BYTES = 8 * 1024 * 1024
MAX_SHARD_BYTES = 256 * 1024 * 1024


class ArtifactError(ValueError):
    """Invalid, incompatible or incomplete City artifact."""


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def _read(path: Path, limit: int) -> dict:
    if path.stat().st_size > limit:
        raise ArtifactError(f"{path.name}: exceeds byte limit {limit}")
    with path.open(encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ArtifactError(f"{path.name}: expected an object")
    return value


def safe_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or "\\" in relative or PurePosixPath(relative).is_absolute() or PureWindowsPath(relative).is_absolute():
        raise ArtifactError("Invalid relative artifact path")
    root = root.resolve()
    target = (root / relative).resolve(strict=True)
    if not target.is_relative_to(root) or target == root:
        raise ArtifactError("Artifact path escapes its directory")
    return target


def load_manifest(path: str | Path, *, revision: str | None = None) -> dict:
    value = _read(Path(path), MAX_MANIFEST_BYTES)
    if value.get("schemaVersion") != 1 or value.get("kind") != "mathlib-declaration-manifest":
        raise ArtifactError("Unsupported declaration manifest schema")
    if value.get("source", {}).get("contract") != CONTRACT:
        raise ArtifactError("Unsupported or missing graph contract")
    environment = value["source"].get("environment", {})
    if any(environment.get(key) != value['source'].get(key) for key in ('repository', 'revision', 'toolchain')):
        raise ArtifactError('Environment evidence does not match source provenance')
    closure = {key: environment.get(key) for key in ("repository", "revision", "toolchain")}
    closure["version"] = 1
    closure["dependencies"] = sorted([{key: dep[key] for key in ("name", "repository", "revision")} for dep in environment.get("dependencies", [])], key=lambda dep: dep["name"])
    identity = "sha256:" + hashlib.sha256(json.dumps(closure, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    if value["source"].get("environmentId") != identity or environment.get("id") != identity:
        raise ArtifactError("Package closure identity does not match its evidence")
    if revision and value["source"].get("revision") != revision:
        raise ArtifactError("Requested source revision does not match")
    if not isinstance(value.get("coverage"), list) or not isinstance(value.get("shards"), list):
        raise ArtifactError("Missing coverage or shards")
    return value


def iter_shards(path: str | Path, *, revision: str | None = None,
                max_shard_bytes: int = MAX_SHARD_BYTES) -> Iterator[dict]:
    """Verify each checksum/provenance before yielding a shard; verify totals on exhaustion."""
    path = Path(path)
    manifest = load_manifest(path, revision=revision)
    source = manifest["source"]
    coverage = {}
    for row in manifest["coverage"]:
        if row.get("status") not in ("complete", "partial") or row.get("module") in coverage:
            raise ArtifactError("Invalid or duplicate manifest coverage")
        coverage[row["module"]] = row["status"]
    seen_paths, covered = set(), set()
    declarations = dependencies = 0
    fields = ("repository", "revision", "toolchain", "extractor", "extractorSha256",
              "adapterSha256", "environmentAdapterSha256", "buildVerified", "sourceId", "environment", "environmentId", "dependencyMathlib", "contract")
    for entry in manifest["shards"]:
        target = safe_path(path.parent, entry["path"])
        if target in seen_paths:
            raise ArtifactError("Duplicate shard")
        seen_paths.add(target)
        size = target.stat().st_size
        if size > max_shard_bytes or entry.get("bytes", size) != size:
            raise ArtifactError("Shard exceeds byte bound or recorded size")
        if digest(target) != entry["sha256"]:
            raise ArtifactError("Shard SHA-256 mismatch")
        part = _read(target, max_shard_bytes)
        if part.get("schemaVersion") != 1 or any(part.get("source", {}).get(k) != source.get(k) for k in fields):
            raise ArtifactError("Inconsistent shard provenance")
        owned = set()
        for row in part["coverage"]:
            module = row["module"]
            if module in covered or coverage.get(module) != row["status"]:
                raise ArtifactError("Overlapping or mismatched shard coverage")
            covered.add(module)
            owned.add(module)
        ids = set()
        for row in part["declarations"]:
            if row["module"] not in owned or not isinstance(row["id"], str) or not row["id"] or row["id"] in ids:
                raise ArtifactError("Invalid declaration identity or module")
            ids.add(row["id"])
            if not isinstance(row.get("private"), bool) or not isinstance(row.get("generated"), bool):
                raise ArtifactError("Missing visibility/generated indicators")
            for key in ("namespace", "path", "directory", "sourceRange", "statement", "docstring"):
                if key not in row:
                    raise ArtifactError(f"Missing declaration metadata: {key}")
        for edge in part["dependencies"]:
            if edge["from"] not in ids or edge.get("referenceKind") not in ("type", "proof", "value") or edge.get("targetScope") not in ("internal", "external", "unresolved"):
                raise ArtifactError("Invalid dependency identity or semantics")
            if edge["targetScope"] == "internal" and (edge.get("targetSource") != source["sourceId"] or edge.get("targetRevision") != source["revision"] or edge.get("targetEnvironmentId") != source["environmentId"]):
                raise ArtifactError("Internal edge crosses an environment boundary")
        if entry.get("declarations", len(part["declarations"])) != len(part["declarations"]) or entry.get("dependencies", len(part["dependencies"])) != len(part["dependencies"]):
            raise ArtifactError("Shard record counts mismatch")
        declarations += len(part["declarations"])
        dependencies += len(part["dependencies"])
        yield part
        del part
    if covered != set(coverage) or declarations != manifest["counts"]["declarations"] or dependencies != manifest["counts"]["dependencies"]:
        raise ArtifactError("Incomplete artifact counts or coverage")


def open_bundle(path: str | Path) -> dict:
    """Read a collection descriptor without declaring its independent libraries compatible."""
    path = Path(path)
    bundle = _read(path, MAX_MANIFEST_BYTES)
    if bundle.get("kind") != "city-graph-bundle" or bundle.get("schemaVersion") != 1:
        raise ArtifactError("Unsupported graph bundle")
    if bundle.get("compatibility", {}).get("mode") not in ("independent", "dependency-compatible"):
        raise ArtifactError("Missing environment compatibility mode")
    metadata_by_source = {}
    for source, library in bundle["libraries"].items():
        manifest = safe_path(path.parent, library["manifest"])
        if digest(manifest) != library["sha256"]:
            raise ArtifactError("Library manifest checksum mismatch")
        metadata = load_manifest(manifest, revision=library["revision"])["source"]
        metadata_by_source[source] = metadata
        if metadata["sourceId"] != source or metadata["environmentId"] != library["environmentId"]:
            raise ArtifactError("Library environment mismatch")
    if bundle["compatibility"]["mode"] == "dependency-compatible":
        mathlib, physlib = (bundle["libraries"].get(key) for key in ("mathlib", "physlib"))
        dependency = metadata_by_source.get('physlib', {}).get('dependencyMathlib') or {}
        if not mathlib or not physlib or dependency.get("revision") != mathlib["revision"] or dependency.get("environmentId") != mathlib["environmentId"] or metadata_by_source['physlib']['toolchain'] != metadata_by_source['mathlib']['toolchain']:
            raise ArtifactError("Falsely compatible library collection")
    return bundle


def logical_key(source: str, name: str) -> tuple[str, str]:
    """Exact name only: never fuzzy match, strip namespaces or demangle private names."""
    return source, name
