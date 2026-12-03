from __future__ import annotations

import copy
import dataclasses
import datetime
import io
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag.api.cli import main, resolve_sources
from physrag.policy.base import TagPolicy
from physrag.policy.tauceti_security import TAUCETI_SECURITY
from physrag.registry.loader import parse_registry
from physrag.registry.urls import comparable_url
from physrag.resolve import resolver as resolver_module
from physrag.resolve.git import RemoteCache
from physrag.resolve.ledger import TagLedger
from physrag.resolve.resolver import ResolutionReport, ResolvedSource, Resolver, Status
from support.git_remote import LocalRemote, lake_project, locked

EXAMPLE_URL = "https://github.com/example/Example.git"
DEP_URL = "https://github.com/example/Dep"
TAUCETI_URL = "https://github.com/TauCetiProject/TauCeti.git"
BOT = "audit-bot@example.test"
NOW = datetime.datetime(2026, 12, 3, 12, 0, tzinfo=datetime.UTC)


class World:
    """Local repositories standing in for the registry's remotes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.remotes: dict[str, LocalRemote] = {}

    def remote(self, url: str) -> LocalRemote:
        if url not in self.remotes:
            self.remotes[url] = LocalRemote(self.root / f"remote{len(self.remotes)}")
        return self.remotes[url]

    @property
    def url_map(self) -> dict[str, str]:
        return {comparable_url(url): remote.url for url, remote in self.remotes.items()}

    def resolve(
        self, sources: list[dict[str, Any]], policies: Mapping[str, TagPolicy] | None = None
    ) -> ResolutionReport:
        registry = parse_registry(yaml.safe_dump(registry_document(sources)))
        cache = RemoteCache(self.root / "cache", protocols=("file",), url_map=self.url_map)
        resolver = Resolver(registry, cache, TagLedger(self.root / "cache" / "ledger.json"))
        if policies is not None:
            resolver.policies = policies
        return resolver.resolve(now=NOW)


def registry_document(sources: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema_version": 1, "allowed_hosts": ["github.com"], "sources": sources}


def only(report: ResolutionReport) -> ResolvedSource:
    (source,) = report.sources
    return source


def problems(source: ResolvedSource) -> list[tuple[str, str]]:
    return [(problem.location, problem.message) for problem in source.problems]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture
def dep(world: World) -> str:
    return world.remote(DEP_URL).commit({"lean-toolchain": "leanprover/lean4:v4.35.0\n"})


@pytest.fixture
def project(dep: str) -> dict[str, str | bytes | None]:
    return dict(lake_project(packages=[locked("dep", DEP_URL, dep)]))


# A fourth source needs only configuration


def test_fourth_source_resolves_by_configuration_alone(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None], dep: str
) -> None:
    commit = world.remote(EXAMPLE_URL).commit(project)
    resolved = only(world.resolve([source]))

    assert resolved.status is Status.RESOLVED
    assert resolved.problems == ()
    assert resolved.discovery is not None
    assert resolved.discovery.commit == commit
    assert resolved.elaboration == resolved.discovery
    environment = resolved.environment
    assert environment is not None
    assert environment.toolchain == "leanprover/lean4:v4.36.0"
    assert environment.lake is not None
    assert (environment.lake.file, environment.lake.package, environment.lake.libraries) == (
        "lakefile.toml",
        "Example",
        ("Example",),
    )
    assert environment.roots_verified
    assert environment.manifest_version == "1.3.0"
    (package,) = environment.packages
    assert (package.package.name, package.package.rev, package.toolchain) == (
        "dep",
        dep,
        "leanprover/lean4:v4.35.0",
    )
    assert sorted(environment.files) == ["lake-manifest.json", "lakefile.toml", "lean-toolchain"]
    assert environment.environment_id is not None
    assert environment.environment_id.startswith("sha256:")
    assert environment.environment_id == only(world.resolve([source])).environment.environment_id  # type: ignore[union-attr]


def test_environment_id_follows_the_locked_revisions(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None]
) -> None:
    remote = world.remote(EXAMPLE_URL)
    remote.commit(project)
    first = only(world.resolve([source])).environment
    newer_dep = world.remote(DEP_URL).commit({"lean-toolchain": "leanprover/lean4:v4.36.0\n"})
    remote.commit(lake_project(packages=[locked("dep", DEP_URL, newer_dep)]))
    second = only(world.resolve([source])).environment
    assert first is not None
    assert second is not None
    assert first.environment_id != second.environment_id


def test_lake_project_in_a_subdirectory(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None]
) -> None:
    world.remote(EXAMPLE_URL).commit({f"lean/{name}": content for name, content in project.items()})
    source["subdirectory"] = "lean"
    resolved = only(world.resolve([source]))
    assert resolved.status is Status.RESOLVED, resolved.problems
    assert resolved.environment is not None
    assert resolved.environment.subdirectory == "lean"
    assert "lean/lake-manifest.json" in resolved.environment.files
    assert resolved.environment.lake is not None
    assert resolved.environment.lake.file == "lean/lakefile.toml"


def test_project_without_dependencies_needs_no_manifest(
    world: World, source: dict[str, Any]
) -> None:
    world.remote(EXAMPLE_URL).commit(lake_project())
    resolved = only(world.resolve([source]))
    assert resolved.status is Status.RESOLVED
    assert resolved.environment is not None
    assert resolved.environment.packages == ()
    assert resolved.environment.manifest_version is None


def test_lean_lakefile_is_not_evaluated(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None]
) -> None:
    project["lakefile.toml"] = None
    project["lakefile.lean"] = "import Lake\nopen Lake DSL\npackage example\n"
    world.remote(EXAMPLE_URL).commit(project)
    resolved = only(world.resolve([source]))
    assert resolved.status is Status.RESOLVED
    assert resolved.environment is not None
    assert resolved.environment.lake is not None
    assert not resolved.environment.lake.evaluated
    assert not resolved.environment.roots_verified
    assert resolved.environment.lake.to_json()["note"] == resolver_module.SANDBOX_NOTE


# Quarantine: every failure is a problem, nothing is guessed


@pytest.mark.parametrize(
    ("changes", "location", "message"),
    [
        ({"lean-toolchain": None}, "example:lean-toolchain", "is missing"),
        ({"lean-toolchain": "latest"}, "example:lean-toolchain", "owner/repo:version"),
        ({"lakefile.lean": "import Lake"}, "example:lakefile.lean", "exactly one configuration"),
        ({"lakefile.toml": None}, "example:lakefile.toml", "not a Lake project"),
        ({"lakefile.toml": "name = "}, "example:lakefile.toml", "not valid TOML"),
        ({"lake-manifest.json": None}, "example:lake-manifest.json", "dependency lock is required"),
        ({"lake-manifest.json": "{"}, "example:lake-manifest.json", "not valid JSON"),
    ],
)
def test_broken_projects_are_quarantined(
    world: World,
    source: dict[str, Any],
    project: dict[str, str | bytes | None],
    changes: dict[str, str | None],
    location: str,
    message: str,
) -> None:
    project.update(changes)
    world.remote(EXAMPLE_URL).commit(project)
    resolved = only(world.resolve([source]))
    assert resolved.status is Status.QUARANTINED
    assert any(loc == location and message in text for loc, text in problems(resolved)), problems(
        resolved
    )
    if resolved.environment is not None:
        assert resolved.environment.environment_id is None


def test_lean_lakefile_without_a_manifest_is_quarantined(
    world: World, source: dict[str, Any]
) -> None:
    files = {k: v for k, v in lake_project().items() if k != "lakefile.toml"}
    files["lakefile.lean"] = "import Lake"
    world.remote(EXAMPLE_URL).commit(files)
    resolved = only(world.resolve([source]))
    assert problems(resolved) == [
        ("example:lake-manifest.json", "is missing; a dependency lock is required (§4.2)")
    ]


def test_roots_must_be_declared_libraries(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None]
) -> None:
    world.remote(EXAMPLE_URL).commit(project)
    source["roots"].append({"module": "Missing", "tier": "alpha"})
    resolved = only(world.resolve([source]))
    assert problems(resolved) == [
        (
            "example:lakefile.toml",
            "declares no lean_lib 'Missing', which the registry lists as a root",
        )
    ]
    assert resolved.environment is not None
    assert not resolved.environment.roots_verified


def test_dependencies_on_other_hosts_are_refused(
    world: World, source: dict[str, Any], dep: str
) -> None:
    world.remote(EXAMPLE_URL).commit(
        lake_project(packages=[locked("dep", "https://gitlab.com/example/Dep", dep)])
    )
    resolved = only(world.resolve([source]))
    assert problems(resolved) == [
        ("example:packages.dep", "host 'gitlab.com' is not in allowed_hosts")
    ]


@pytest.mark.usefixtures("dep")
def test_locked_commits_must_exist_upstream(world: World, source: dict[str, Any]) -> None:
    world.remote(EXAMPLE_URL).commit(lake_project(packages=[locked("dep", DEP_URL, "0" * 40)]))
    ((location, message),) = problems(only(world.resolve([source])))
    assert location == "example:packages.dep"
    assert message.startswith("locked commit 000000000000 could not be fetched or read")


def test_oversized_and_linked_files_are_refused(
    world: World,
    source: dict[str, Any],
    project: dict[str, str | bytes | None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project["lakefile.toml"] = None
    remote = world.remote(EXAMPLE_URL)
    remote.commit(project)
    remote.symlink("lakefile.toml", "../../outside")
    monkeypatch.setattr(resolver_module, "MANIFEST_MAX_BYTES", 10)
    found = problems(only(world.resolve([source])))
    assert (
        "example:lakefile.toml",
        "is not a regular file (mode 120000); links are never followed",
    ) in found
    assert any(
        loc == "example:lake-manifest.json" and "the limit is 10" in msg for loc, msg in found
    )


def test_unreachable_ref_is_reported(world: World, source: dict[str, Any]) -> None:
    world.remote(EXAMPLE_URL).commit(lake_project())
    source["ref"] = "refs/heads/absent"
    resolved = only(world.resolve([source]))
    ((location, message),) = problems(resolved)
    assert (location, resolved.status) == ("example", Status.QUARANTINED)
    assert message.startswith("git fetch failed")


# What gets built


def test_disabled_sources_are_not_fetched(world: World, source: dict[str, Any]) -> None:
    source["enabled"] = False
    resolved = only(world.resolve([source]))
    assert resolved.status is Status.DISABLED
    assert world.remotes == {}


def test_fixed_elaboration_ref(world: World, source: dict[str, Any]) -> None:
    remote = world.remote(EXAMPLE_URL)
    built = remote.commit(lake_project())
    remote.tag("v1.0.0", built)
    remote.commit(lake_project(toolchain="leanprover/lean4:v4.37.0"))
    source["elaboration_ref"] = {"ref": "refs/tags/v1.0.0"}
    resolved = only(world.resolve([source]))
    assert resolved.elaboration is not None
    assert resolved.discovery is not None
    assert resolved.elaboration.commit == built != resolved.discovery.commit
    assert resolved.environment is not None
    assert resolved.environment.toolchain == "leanprover/lean4:v4.36.0"


def test_source_only_head_without_elaboration_ref_builds_nothing(
    world: World, source: dict[str, Any]
) -> None:
    world.remote(EXAMPLE_URL).commit(lake_project())
    source["trust"]["head"] = "source_only"
    resolved = only(world.resolve([source]))
    assert (resolved.status, resolved.elaboration, resolved.environment) == (
        Status.RESOLVED,
        None,
        None,
    )
    assert resolved.source_only


def audited_upstream(world: World, *, eligible: bool = True) -> tuple[TagPolicy, str]:
    remote = world.remote(TAUCETI_URL)
    bootstrap = remote.commit(lake_project("TauCeti"))
    audited = remote.commit(lake_project("TauCeti", toolchain="leanprover/lean4:v4.37.0-rc1"))
    remote.git("branch", "security-audit", audited)
    remote.commit(lake_project("TauCeti", toolchain="leanprover/lean4:v4.38.0"))
    remote.tag("main-2026-12-02", audited, tagger_email=BOT if eligible else "x@example.test")
    policy = dataclasses.replace(TAUCETI_SECURITY, bootstrap=bootstrap, snapshot_tagger=BOT)
    return policy, audited


def test_policy_selects_the_tag_that_is_built(world: World, audited_source: dict[str, Any]) -> None:
    policy, audited = audited_upstream(world)
    resolved = only(world.resolve([audited_source], {"tauceti_security": policy}))
    assert resolved.status is Status.RESOLVED, resolved.problems
    assert resolved.source_only
    assert resolved.elaboration == resolver_module.ResolvedRef(
        "refs/tags/main-2026-12-02", audited, "tauceti_security"
    )
    assert resolved.environment is not None
    assert resolved.environment.toolchain == "leanprover/lean4:v4.37.0-rc1"
    assert resolved.policy is not None
    assert resolved.to_json()["policy"] == resolved.policy.to_json()


def test_no_eligible_tag_quarantines_the_source(
    world: World, audited_source: dict[str, Any]
) -> None:
    policy, _ = audited_upstream(world, eligible=False)
    resolved = only(world.resolve([audited_source], {"tauceti_security": policy}))
    assert resolved.status is Status.QUARANTINED
    assert ("external:elaboration_ref", "no tag is eligible") in problems(resolved)
    assert resolved.environment is None


def test_policy_must_apply_to_the_source(world: World, audited_source: dict[str, Any]) -> None:
    audited_upstream(world)
    resolved = only(world.resolve([audited_source], {}))
    assert problems(resolved) == [
        ("external:elaboration_ref", "policy 'tauceti_security' does not apply to this source")
    ]


def test_report_json(world: World, source: dict[str, Any]) -> None:
    world.remote(EXAMPLE_URL).commit(lake_project())
    report = world.resolve([source])
    document = report.to_json()
    assert document["schema_version"] == 1
    assert document["resolved_at"] == "2026-12-03T12:00:00Z"
    assert report.ok
    json.dumps(document)


# The command line


def write_config(world: World, sources: list[dict[str, Any]]) -> Path:
    path = world.root / "sources.yaml"
    path.write_text(yaml.safe_dump(registry_document(sources)), encoding="utf-8")
    return path


def run_resolve(
    world: World,
    config: Path,
    *,
    as_json: bool = False,
    ids: list[str] | None = None,
    **kwargs: Any,
) -> tuple[int, str]:
    out = io.StringIO()
    code = resolve_sources(
        config,
        only=ids,
        cache_dir=world.root / "cache",
        as_json=as_json,
        out=out,
        protocols=("file",),
        url_map=world.url_map,
        now=NOW,
        **kwargs,
    )
    return code, out.getvalue()


def test_resolve_command_text(
    world: World,
    source: dict[str, Any],
    audited_source: dict[str, Any],
    project: dict[str, str | bytes | None],
) -> None:
    world.remote(EXAMPLE_URL).commit(project)
    policy, _ = audited_upstream(world)
    disabled = copy.deepcopy(source)
    disabled.update(id="off", url="https://github.com/example/Off.git", enabled=False)
    config = write_config(world, [source, audited_source, disabled])

    code, output = run_resolve(world, config, policies={"tauceti_security": policy})
    assert code == 0, output
    lines = output.splitlines()
    assert lines[0] == "example: resolved"
    assert "  builds       the discovery commit" in lines
    assert "  lake         lakefile.toml: package Example; libraries Example" in lines
    assert "  packages     1 locked: dep" in lines
    assert any(line.startswith("  environment  sha256:") for line in lines)
    assert any(line.endswith("(source text only)") for line in lines)
    assert "  policy       tauceti_security: 1 tag(s) checked, 1 eligible" in lines
    assert any(line.startswith("  builds       refs/tags/main-2026-12-02 -> ") for line in lines)
    assert "off: disabled" in lines
    assert lines[-1] == "2 resolved, 0 quarantined, 1 disabled."
    assert (world.root / "cache" / "tag-ledger.json").exists()


def test_resolve_command_reports_quarantine_and_lean_lakefiles(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None]
) -> None:
    project["lakefile.toml"] = None
    project["lakefile.lean"] = "import Lake"
    project["lean-toolchain"] = "latest"
    world.remote(EXAMPLE_URL).commit(project)
    code, output = run_resolve(world, write_config(world, [source]))
    assert code == 1
    assert "  lake         lakefile.lean: not evaluated, needs the sandbox (§9.1)" in output
    assert "  toolchain    unknown" in output
    assert "  problem      example:lean-toolchain: " in output
    assert output.splitlines()[-1] == "0 resolved, 1 quarantined."


def test_resolve_command_json(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None], dep: str
) -> None:
    world.remote(EXAMPLE_URL).commit(project)
    code, output = run_resolve(world, write_config(world, [source]), as_json=True)
    document = json.loads(output)
    assert code == 0
    assert document["sources"][0]["status"] == "resolved"
    environment = document["sources"][0]["environment"]
    assert environment["lake"]["note"] is None
    assert environment["packages"] == [
        {
            "name": "dep",
            "url": DEP_URL,
            "rev": dep,
            "input_rev": "main",
            "sub_dir": None,
            "scope": "",
            "inherited": False,
            "toolchain": "leanprover/lean4:v4.35.0",
        }
    ]


def test_resolve_command_selects_sources(world: World, source: dict[str, Any]) -> None:
    config = write_config(world, [source])
    code, output = run_resolve(world, config, ids=["nope"])
    assert (code, output) == (2, f"{config.as_posix()}: no source with id nope\n")
    world.remote(EXAMPLE_URL).commit(lake_project())
    assert run_resolve(world, config, ids=["example"])[0] == 0


def test_resolve_command_refuses_a_corrupt_ledger(world: World, source: dict[str, Any]) -> None:
    (world.root / "cache").mkdir()
    (world.root / "cache" / "tag-ledger.json").write_text("[]", encoding="utf-8")
    code, output = run_resolve(world, write_config(world, [source]))
    assert code == 1
    assert "is not a tag ledger; delete it to start a new ledger" in output


def test_resolve_command_reports_an_invalid_registry(world: World, source: dict[str, Any]) -> None:
    source["url"] = "http://github.com/example/Example.git"
    code, output = run_resolve(world, write_config(world, [source]), as_json=True)
    assert code == 1
    assert json.loads(output)["valid"] is False


def test_resolve_through_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "sources",
            "resolve",
            "--config",
            str(tmp_path / "absent.yaml"),
            "--cache-dir",
            str(tmp_path),
        ]
    )
    assert code == 1
    assert "cannot be read" in capsys.readouterr().out


def test_shared_dependency_is_read_once_for_every_source(
    world: World, source: dict[str, Any], project: dict[str, str | bytes | None]
) -> None:
    world.remote(EXAMPLE_URL).commit(project)
    second = copy.deepcopy(source)
    second.update(id="second", url="https://github.com/example/Second.git")
    world.remote(second["url"]).commit(project)
    report = world.resolve([source, second])
    toolchains = [
        source.environment.packages[0].toolchain
        for source in report.sources
        if source.environment is not None
    ]
    assert toolchains == ["leanprover/lean4:v4.35.0"] * 2


def test_resolve_command_text_for_source_text_only_and_non_lake_projects(
    world: World, source: dict[str, Any]
) -> None:
    files = dict(lake_project())
    world.remote(EXAMPLE_URL).commit(files)
    text_only = copy.deepcopy(source)
    text_only["trust"]["head"] = "source_only"
    code, output = run_resolve(world, write_config(world, [text_only]))
    assert code == 0
    assert "  builds       nothing: source text only\n" in output

    world.remote(EXAMPLE_URL).commit({"lakefile.toml": None})
    code, output = run_resolve(world, write_config(world, [source]))
    assert code == 1
    assert "  lake " not in output
    assert "not a Lake project" in output
