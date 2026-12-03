"""Resolve each registry source to exact commits, a toolchain and its locked dependency
closure, without running anything from the repositories (SPECIFICATION §4.2, D01).

For each enabled source:

1. Resolve the discovery ref to a commit.
2. Decide what may be built: the discovery commit, a fixed elaboration ref, or the tag that
   a named policy module selects. A ``source_only`` head with no elaboration ref builds nothing.
3. At that commit, read ``lean-toolchain``, the Lake configuration and ``lake-manifest.json``.
   Check every locked package's URL against ``allowed_hosts`` and fetch its commit, so that
   a pin which no longer exists upstream is caught now rather than at build time.

Every failure is reported as a problem and quarantines the source. Nothing is guessed: a
``lakefile.lean`` is reported as needing sandboxed evaluation, because reading it means
running it.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from physrag.policy import POLICIES
from physrag.policy.base import TagPolicy, TagSelection
from physrag.registry.checks import Problem, url_problems
from physrag.registry.models import FixedRef, HeadHandling, PolicyTagSelector, Registry, Source
from physrag.registry.urls import comparable_url
from physrag.resolve.git import (
    CachedRepository,
    FileTooLarge,
    GitError,
    NotARegularFile,
    RemoteCache,
)
from physrag.resolve.lake import (
    LAKEFILE_MAX_BYTES,
    MANIFEST_MAX_BYTES,
    TOOLCHAIN_MAX_BYTES,
    LakeFormatError,
    LockedPackage,
    parse_lakefile_toml,
    parse_manifest,
    parse_toolchain,
)
from physrag.resolve.ledger import TagLedger

REPORT_SCHEMA_VERSION: Final = 1
SANDBOX_NOTE: Final = "lakefile.lean is a Lean program; reading it waits for the sandbox (§9.1)"


class Status(StrEnum):
    RESOLVED = "resolved"
    QUARANTINED = "quarantined"
    DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class ResolvedRef:
    ref: str
    commit: str
    selected_by: str | None = None

    def to_json(self) -> dict[str, object]:
        return {"ref": self.ref, "commit": self.commit, "selected_by": self.selected_by}


@dataclass(frozen=True, slots=True)
class LakeConfig:
    file: str
    evaluated: bool
    package: str | None
    libraries: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        return {
            "file": self.file,
            "evaluated": self.evaluated,
            "package": self.package,
            "libraries": list(self.libraries),
            "note": None if self.evaluated else SANDBOX_NOTE,
        }


@dataclass(frozen=True, slots=True)
class ResolvedPackage:
    package: LockedPackage
    toolchain: str | None

    def to_json(self) -> dict[str, object]:
        package = self.package
        return {
            "name": package.name,
            "url": package.url,
            "rev": package.rev,
            "input_rev": package.input_rev,
            "sub_dir": package.sub_dir,
            "scope": package.scope,
            "inherited": package.inherited,
            "toolchain": self.toolchain,
        }


@dataclass(frozen=True, slots=True)
class Environment:
    """What a build of one commit needs, pinned (SPECIFICATION §4.2)."""

    commit: str
    tree: str
    subdirectory: str | None
    toolchain: str | None
    lake: LakeConfig | None
    roots_verified: bool
    manifest_version: str | None
    packages: tuple[ResolvedPackage, ...]
    files: Mapping[str, str]
    environment_id: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "commit": self.commit,
            "tree": self.tree,
            "subdirectory": self.subdirectory,
            "toolchain": self.toolchain,
            "lake": self.lake.to_json() if self.lake else None,
            "roots_verified": self.roots_verified,
            "manifest_version": self.manifest_version,
            "packages": [package.to_json() for package in self.packages],
            "files": dict(self.files),
            "environment_id": self.environment_id,
        }


@dataclass(frozen=True, slots=True)
class ResolvedSource:
    id: str
    status: Status
    discovery: ResolvedRef | None
    elaboration: ResolvedRef | None
    source_only: bool
    policy: TagSelection | None
    environment: Environment | None
    problems: tuple[Problem, ...]

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.id,
            "status": str(self.status),
            "discovery": self.discovery.to_json() if self.discovery else None,
            "elaboration": self.elaboration.to_json() if self.elaboration else None,
            "source_only": self.source_only,
            "policy": self.policy.to_json() if self.policy else None,
            "environment": self.environment.to_json() if self.environment else None,
            "problems": [
                {"location": problem.location, "message": problem.message}
                for problem in self.problems
            ],
        }


@dataclass(frozen=True, slots=True)
class ResolutionReport:
    resolved_at: str
    sources: tuple[ResolvedSource, ...]

    @property
    def ok(self) -> bool:
        return all(source.status is not Status.QUARANTINED for source in self.sources)

    def to_json(self) -> dict[str, object]:
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "resolved_at": self.resolved_at,
            "sources": [source.to_json() for source in self.sources],
        }


def environment_id(
    source: Source, commit: str, toolchain: str, packages: Collection[LockedPackage]
) -> str:
    """Content-addressed identity of an environment: same inputs, same ID."""
    canonical = {
        "source": comparable_url(source.url),
        "commit": commit,
        "subdirectory": source.subdirectory,
        "toolchain": toolchain,
        "packages": [
            {"name": p.name, "url": comparable_url(p.url), "rev": p.rev, "sub_dir": p.sub_dir}
            for p in sorted(packages, key=lambda p: p.name)
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


@dataclass(slots=True)
class Resolver:
    registry: Registry
    cache: RemoteCache
    ledger: TagLedger
    policies: Mapping[str, TagPolicy] = field(default_factory=lambda: POLICIES)
    _package_toolchains: dict[tuple[str, str, str | None], tuple[str | None, str | None]] = field(
        init=False, default_factory=dict
    )

    def resolve(
        self, only: Collection[str] | None = None, *, now: datetime.datetime | None = None
    ) -> ResolutionReport:
        moment = now or datetime.datetime.now(datetime.UTC)
        return ResolutionReport(
            resolved_at=moment.isoformat(timespec="seconds").replace("+00:00", "Z"),
            sources=tuple(
                self.resolve_source(source)
                for source in self.registry.sources
                if only is None or source.id in only
            ),
        )

    def resolve_source(self, source: Source) -> ResolvedSource:
        source_only = source.trust.head is HeadHandling.SOURCE_ONLY
        if not source.enabled:
            return ResolvedSource(
                source.id, Status.DISABLED, None, None, source_only, None, None, ()
            )
        problems: list[Problem] = []
        discovery = elaboration = None
        selection: TagSelection | None = None
        environment: Environment | None = None
        history = isinstance(source.elaboration_ref, PolicyTagSelector)
        try:
            repository = self.cache.repository(source.url)
            discovery = ResolvedRef(source.ref, repository.resolve_ref(source.ref, history=history))
            match source.elaboration_ref:
                case PolicyTagSelector(policy=name):
                    selection = self._select(source, name, repository, problems)
                    if selection is not None and selection.selected is not None:
                        chosen = selection.selected
                        elaboration = ResolvedRef(
                            f"refs/tags/{chosen.tag}", chosen.commit or "", name
                        )
                case FixedRef(ref=ref):
                    elaboration = ResolvedRef(ref, repository.resolve_ref(ref, history=history))
                case None if not source_only:
                    elaboration = discovery
            if elaboration is not None:
                environment = self._environment(source, repository, elaboration.commit, problems)
        except GitError as error:
            problems.append(Problem(source.id, str(error)))
        return ResolvedSource(
            id=source.id,
            status=Status.QUARANTINED if problems else Status.RESOLVED,
            discovery=discovery,
            elaboration=elaboration,
            source_only=source_only,
            policy=selection,
            environment=environment,
            problems=tuple(problems),
        )

    def _select(
        self, source: Source, name: str, repository: CachedRepository, problems: list[Problem]
    ) -> TagSelection | None:
        location = f"{source.id}:elaboration_ref"
        policy = self.policies.get(name)
        if policy is None or policy.repository != comparable_url(source.url):
            problems.append(Problem(location, f"policy {name!r} does not apply to this source"))
            return None
        selection = policy.select(repository, self.ledger)
        problems += [Problem(location, message) for message in selection.problems]
        return selection

    def _environment(
        self, source: Source, repository: CachedRepository, commit: str, problems: list[Problem]
    ) -> Environment:
        before = len(problems)
        files = _CommitFiles(repository, commit, source, problems)

        toolchain: str | None = None
        toolchain_data = files.read("lean-toolchain", TOOLCHAIN_MAX_BYTES, required=True)
        if toolchain_data is not None:
            try:
                toolchain = parse_toolchain(toolchain_data)
            except LakeFormatError as error:
                problems.append(Problem(files.location("lean-toolchain"), str(error)))

        lake, roots_verified, needs_lock = self._lake_config(source, files, problems)

        manifest_version: str | None = None
        packages: tuple[ResolvedPackage, ...] = ()
        manifest_data = files.read("lake-manifest.json", MANIFEST_MAX_BYTES)
        if manifest_data is None:
            if needs_lock and not files.failed("lake-manifest.json"):
                problems.append(
                    Problem(
                        files.location("lake-manifest.json"),
                        "is missing; a dependency lock is required (§4.2)",
                    )
                )
        else:
            try:
                manifest = parse_manifest(manifest_data)
            except LakeFormatError as error:
                problems.append(Problem(files.location("lake-manifest.json"), str(error)))
            else:
                manifest_version = manifest.version
                packages = tuple(
                    self._package(source, package, problems) for package in manifest.packages
                )

        complete = len(problems) == before and toolchain is not None
        return Environment(
            commit=commit,
            tree=repository.tree(commit),
            subdirectory=source.subdirectory,
            toolchain=toolchain,
            lake=lake,
            roots_verified=roots_verified,
            manifest_version=manifest_version,
            packages=packages,
            files=dict(files.digests),
            environment_id=(
                environment_id(source, commit, toolchain, [p.package for p in packages])
                if complete and toolchain is not None
                else None
            ),
        )

    def _lake_config(
        self, source: Source, files: _CommitFiles, problems: list[Problem]
    ) -> tuple[LakeConfig | None, bool, bool]:
        """The Lake configuration, whether the registry's roots were verified against it, and
        whether the project needs a dependency lock."""
        toml_data = files.read("lakefile.toml", LAKEFILE_MAX_BYTES)
        lean_data = files.read("lakefile.lean", LAKEFILE_MAX_BYTES)
        if toml_data is not None and lean_data is not None:
            problems.append(
                Problem(
                    files.location("lakefile.lean"),
                    "lakefile.toml exists too; a Lake project must have exactly one configuration",
                )
            )
            return None, False, True
        if lean_data is not None:
            config = LakeConfig(files.prefix + "lakefile.lean", False, None, ())
            return config, False, True
        if toml_data is None:
            if not files.failed("lakefile.toml") and not files.failed("lakefile.lean"):
                problems.append(
                    Problem(
                        files.location("lakefile.toml"),
                        "no lakefile.toml or lakefile.lean: this is not a Lake project",
                    )
                )
            return None, False, True
        try:
            lakefile = parse_lakefile_toml(toml_data)
        except LakeFormatError as error:
            problems.append(Problem(files.location("lakefile.toml"), str(error)))
            return None, False, True
        missing = [root.module for root in source.roots if root.module not in lakefile.libraries]
        problems += [
            Problem(
                files.location("lakefile.toml"),
                f"declares no lean_lib {module!r}, which the registry lists as a root",
            )
            for module in missing
        ]
        config = LakeConfig(
            files.prefix + "lakefile.toml", True, lakefile.package, lakefile.libraries
        )
        return config, not missing, lakefile.has_requires

    def _package(
        self, source: Source, package: LockedPackage, problems: list[Problem]
    ) -> ResolvedPackage:
        location = f"{source.id}:packages.{package.name}"
        url_issues = url_problems(package.url, self.registry.allowed_hosts, location)
        if url_issues:
            problems += url_issues
            return ResolvedPackage(package, None)
        key = (comparable_url(package.url), package.rev, package.sub_dir)
        if key not in self._package_toolchains:
            self._package_toolchains[key] = self._package_toolchain(package)
        toolchain, error = self._package_toolchains[key]
        if error is not None:
            problems.append(Problem(location, error))
        return ResolvedPackage(package, toolchain)

    def _package_toolchain(self, package: LockedPackage) -> tuple[str | None, str | None]:
        """The locked commit's toolchain, or the reason it could not be read."""
        path = f"{package.sub_dir}/lean-toolchain" if package.sub_dir else "lean-toolchain"
        try:
            repository = self.cache.repository(package.url)
            repository.fetch_commit(package.rev)
            data = repository.read_file(package.rev, path, max_bytes=TOOLCHAIN_MAX_BYTES)
            return (parse_toolchain(data) if data is not None else None), None
        except (GitError, LakeFormatError) as error:
            return None, f"locked commit {package.rev[:12]} could not be fetched or read: {error}"


@dataclass(slots=True)
class _CommitFiles:
    """Reads files of one commit under the source's subdirectory, recording a digest of each
    file read and a problem for each file that is too large or not a regular file."""

    repository: CachedRepository
    commit: str
    source: Source
    problems: list[Problem]
    digests: dict[str, str] = field(default_factory=dict)
    _failed: set[str] = field(default_factory=set)

    @property
    def prefix(self) -> str:
        return f"{self.source.subdirectory}/" if self.source.subdirectory else ""

    def location(self, name: str) -> str:
        return f"{self.source.id}:{self.prefix}{name}"

    def failed(self, name: str) -> bool:
        return name in self._failed

    def read(self, name: str, max_bytes: int, *, required: bool = False) -> bytes | None:
        try:
            data = self.repository.read_file(self.commit, self.prefix + name, max_bytes=max_bytes)
        except (FileTooLarge, NotARegularFile) as error:
            self._failed.add(name)
            self.problems.append(Problem(self.location(name), str(error)))
            return None
        if data is None:
            if required:
                self._failed.add(name)
                self.problems.append(Problem(self.location(name), "is missing"))
            return None
        self.digests[self.prefix + name] = "sha256:" + hashlib.sha256(data).hexdigest()
        return data
