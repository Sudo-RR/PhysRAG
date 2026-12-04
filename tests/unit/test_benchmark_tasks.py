from __future__ import annotations

import copy
import dataclasses
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.benchmark.common import load_schema
from physrag.benchmark.rules import Rules, parse_rules
from physrag.benchmark.tasks import (
    MAX_MANIFEST_BYTES,
    BuildableCommit,
    TaskGenerationError,
    TaskManifest,
    TaskManifestInvalid,
    buildable_commits,
    generate_tasks,
    load_task_manifest,
    normalized_subject,
    order_key,
    parse_task_manifest,
    pull_request,
)
from physrag.policy.base import TagCandidate, TagKind, TagPolicy, TagSelection
from physrag.registry.loader import parse_registry
from physrag.registry.models import Registry
from physrag.registry.urls import comparable_url
from physrag.resolve.git import CachedRepository, RemoteCache
from physrag.resolve.ledger import TagLedger
from support.benchmark import registry_document, rules_document
from support.benchmark import source_entry as source
from support.git_remote import LocalRemote

EXAMPLE_URL = "https://github.com/example/Example.git"
EXTERNAL_URL = "https://github.com/example/External.git"
TAUCETI_URL = "https://github.com/TauCetiProject/TauCeti.git"
LEAN = "theorem t : True := trivial\n"


EXTERNAL_TRUST = {"source": "external", "head": "source_only", "execution": "isolated"}


def registry(*sources: dict[str, Any]) -> Registry:
    return parse_registry(yaml.safe_dump(registry_document(*sources)))


def make_rules(**draw: int) -> Rules:
    document = rules_document()
    document["tasks"]["categories"] = {"example": "physics", "external": "external"}
    document["tasks"]["draw"] = {"development": 5, "test": 5, **draw}
    return parse_rules(yaml.safe_dump(document))


class World:
    """An approved source and a source-only one, whose histories exercise every rule."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.example = LocalRemote(root / "example")
        self.external = LocalRemote(root / "external")
        e = self.example
        self.c = {}
        self.c[0] = e.commit(
            {"lean-toolchain": "v1\n", "Example.lean": LEAN, "Example/A.lean": LEAN},
            "initial",
            date="2025-12-15T00:00:00Z",
        )
        self.c[1] = e.commit(
            {"Example/A.lean": LEAN + "-- 1\n"}, "feat: one (#1)", date="2026-01-10T00:00:00Z"
        )
        self.c[2] = e.commit(
            {"Example/A.lean": LEAN + "-- 2\n"},
            "chore: bump",
            date="2026-02-02T00:00:00Z",
            author="updater[bot]",
        )
        self.c[3] = e.commit(
            {"Example/A.lean": LEAN + "-- 3\n"},
            "Merge branch 'side'",
            date="2026-02-03T00:00:00Z",
        )
        self.c[4] = e.commit(
            {"lean-toolchain": "v2\n", "Example/B.lean": LEAN},
            "chore: new toolchain",
            date="2026-02-04T00:00:00Z",
        )
        self.c[5] = e.commit({"README.md": "docs\n"}, "docs only", date="2026-02-05T00:00:00Z")
        self.c[6] = e.commit(
            {"Example/C.lean": LEAN, "Example/D.lean": LEAN, "Example/E.lean": LEAN},
            "feat: three files",
            date="2026-02-06T00:00:00Z",
        )
        self.c[7] = e.commit(
            {"Example/F.lean": LEAN}, "feat: lemma f (#7)", date="2026-02-07T00:00:00Z"
        )
        self.c[8] = e.commit(
            {"Example/F.lean": None},
            f'Revert "feat: lemma f (#7)"\n\nThis reverts commit {self.c[7]}.',
            date="2026-02-08T00:00:00Z",
        )
        self.c[9] = e.commit({"Example/G.lean": LEAN}, "feat: lemma g", date="2026-02-09T00:00:00Z")
        self.c[10] = e.commit(
            {"Example/H.lean": LEAN, "Other/X.lean": LEAN},
            "feat: lemma h (#10)",
            date="2026-03-02T00:00:00Z",
        )
        self.c[11] = e.commit(
            {"Example/G.lean": LEAN + "-- again\n"},
            "feat: lemma G (#11)",
            date="2026-03-03T00:00:00Z",
        )
        self.c[12] = e.commit(
            {"Example/A.lean": None}, "chore: delete a", date="2026-03-04T00:00:00Z"
        )
        self.c[13] = e.commit(
            {"Example.lean": LEAN + "-- root\n"}, "feat: root file", date="2026-03-05T00:00:00Z"
        )
        self.c[14] = e.commit(
            {"Example/I.lean": LEAN}, "feat: after the window", date="2026-04-02T00:00:00Z"
        )

        x = self.external
        self.x = {}
        self.x[0] = x.commit({"External/A.lean": LEAN}, "initial", date="2026-01-05T00:00:00Z")
        self.x[1] = x.commit({"External/B.lean": LEAN}, "feat: x one", date="2026-02-10T00:00:00Z")
        self.x[2] = x.commit({"External/C.lean": LEAN}, "feat: x two", date="2026-02-11T00:00:00Z")
        self.x[3] = x.commit(
            {"External/D.lean": LEAN}, "feat: lemma h", date="2026-03-06T00:00:00Z"
        )

    @property
    def url_map(self) -> dict[str, str]:
        return {
            comparable_url(EXAMPLE_URL): self.example.url,
            comparable_url(EXTERNAL_URL): self.external.url,
            comparable_url(TAUCETI_URL): self.external.url,
        }

    def cache(self, name: str = "history") -> RemoteCache:
        return RemoteCache(self.root / name, protocols=("file",), url_map=self.url_map)

    def registry(self) -> Registry:
        return registry(
            source("example", EXAMPLE_URL, "Example"),
            source(
                "external",
                EXTERNAL_URL,
                "External",
                trust=EXTERNAL_TRUST,
                elaboration_ref={"ref": "refs/heads/main"},
            ),
        )

    def generate(self, rules: Rules | None = None, **kwargs: Any) -> TaskManifest:
        buildable = {
            "external": (BuildableCommit("x0", self.x[0]), BuildableCommit("x2", self.x[2]))
        }
        kwargs.setdefault("buildable", buildable)
        return generate_tasks(rules or make_rules(), self.registry(), self.cache(), **kwargs)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return World(tmp_path_factory.mktemp("world"))


@pytest.fixture(scope="module")
def manifest(world: World) -> TaskManifest:
    return world.generate()


def by_source(manifest: TaskManifest) -> dict[str, Any]:
    return {summary.id: summary for summary in manifest.sources}


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema("tasks.schema.json"))


def test_each_commit_is_excluded_by_the_first_rule_it_fails(
    world: World, manifest: TaskManifest
) -> None:
    example = by_source(manifest)["example"]
    assert example.head == world.c[14]
    # c0 lies before the window; c14 after it.
    assert example.commits == 13
    assert dict(example.excluded) == {
        "no_parent": 0,
        "automated_author": 1,  # c2
        "excluded_subject": 2,  # c3, and c8, the revert
        "environment_change": 1,  # c4
        "no_lean_change": 2,  # c5, and c12, a deletion only
        "too_broad": 1,  # c6, three files with a limit of two
        "unaudited_parent": 0,
        "reverted": 1,  # c7
        "repeated": 1,  # c11 repeats c9's subject
    }
    assert dict(example.eligible) == {"train": 1, "development": 1, "test": 2}
    assert example.buildable_parents is None


def test_source_only_tasks_start_only_from_buildable_commits(
    world: World, manifest: TaskManifest
) -> None:
    external = by_source(manifest)["external"]
    assert external.excluded["no_parent"] == 1  # x0, a root commit inside the window
    assert external.excluded["unaudited_parent"] == 1  # x2 starts from x1, which is not built
    # x3 starts from x2, which may be built, but repeats the subject of c10, landed earlier.
    assert external.excluded["repeated"] == 1
    assert dict(external.eligible) == {"train": 0, "development": 1, "test": 0}
    assert external.buildable_parents == (
        BuildableCommit("x0", world.x[0]),
        BuildableCommit("x2", world.x[2]),
    )


def test_drawn_tasks_follow_the_seeded_order(world: World, manifest: TaskManifest) -> None:
    drawn = [(task.category, task.split, task.rank, task.commit) for task in manifest.tasks]
    example_tests = sorted(
        [world.c[10], world.c[13]], key=lambda c: order_key("test-seed-0001", "example", c)
    )
    assert drawn == [
        ("physics", "development", 1, world.c[9]),
        ("physics", "test", 1, example_tests[0]),
        ("physics", "test", 2, example_tests[1]),
        ("external", "development", 1, world.x[1]),
    ]


def test_task_entries(world: World, manifest: TaskManifest) -> None:
    task = next(task for task in manifest.tasks if task.commit == world.c[10])
    assert task.id == f"example-{world.c[10][:12]}"
    assert (task.parent, task.landed, task.pull_request, task.subject) == (
        world.c[9],
        "2026-03-02T00:00:00Z",
        10,
        "feat: lemma h (#10)",
    )
    # Other/X.lean is outside the registered root.
    assert (task.roots, task.added, task.modified, task.deleted) == (("Example",), 1, 0, 0)
    root_file = next(task for task in manifest.tasks if task.commit == world.c[13])
    assert (root_file.roots, root_file.modified, root_file.pull_request) == (("Example",), 1, None)


def test_drawing_more_extends_the_list(world: World, manifest: TaskManifest) -> None:
    fewer = world.generate(make_rules(test=1))
    tests = [task for task in manifest.tasks if task.split == "test"]
    assert [task for task in fewer.tasks if task.split == "test"] == tests[:1]


def test_generation_is_reproducible_from_pins(world: World, manifest: TaskManifest) -> None:
    heads = {summary.id: summary.head for summary in manifest.sources}
    again = world.generate(heads=heads)
    assert json.dumps(again.to_json()) == json.dumps(manifest.to_json())
    earlier = world.generate(heads={"example": world.c[10]})
    example = by_source(earlier)["example"]
    assert (example.head, example.ref, example.commits) == (world.c[10], "refs/heads/main", 10)


def test_without_buildable_commits_a_source_only_source_has_no_tasks(world: World) -> None:
    external = by_source(world.generate(buildable={}))["external"]
    assert external.eligible == {"train": 0, "development": 0, "test": 0}
    assert external.excluded["unaudited_parent"] == 3


@pytest.mark.parametrize(
    ("categories", "heads", "message"),
    [
        ({"absent": "physics"}, {}, "the registry lacks"),
        ({"example": "physics"}, {"external": "a" * 40}, "pins name sources the rules do not use"),
    ],
)
def test_the_rules_and_pins_must_match_the_registry(
    world: World, categories: dict[str, str], heads: dict[str, str], message: str
) -> None:
    document = rules_document()
    document["tasks"]["categories"] = categories
    with pytest.raises(TaskGenerationError, match=message):
        world.generate(parse_rules(yaml.safe_dump(document)), heads=heads)


def test_disabled_sources_cannot_supply_tasks(world: World) -> None:
    disabled = registry(source("example", EXAMPLE_URL, "Example", enabled=False))
    document = rules_document()
    with pytest.raises(TaskGenerationError, match="disabled sources"):
        generate_tasks(parse_rules(yaml.safe_dump(document)), disabled, world.cache())


# Subjects


@pytest.mark.parametrize(
    ("subject", "expected"),
    [
        ("feat: x (#12)", 12),
        ("Merge pull request #34 from someone/branch", 34),
        ("feat: x", None),
        ("feat: (#12) in the middle", None),
    ],
)
def test_pull_request_numbers(subject: str, expected: int | None) -> None:
    assert pull_request(subject) == expected


def test_normalized_subjects() -> None:
    assert normalized_subject("Feat:  Lemma  X (#12) (#13)") == "feat: lemma x"
    assert normalized_subject("feat: lemma x") == "feat: lemma x"
    assert normalized_subject("(#1)") == ""


def test_upstream_subjects_are_cleaned_and_wordless_ones_never_repeat(tmp_path: Path) -> None:
    remote = LocalRemote(tmp_path / "bare")
    remote.commit({"Example.lean": LEAN}, "initial", date="2026-01-20T00:00:00Z")
    remote.commit({"Example/A.lean": LEAN}, "(#1)", date="2026-02-02T00:00:00Z")
    remote.commit({"Example/B.lean": LEAN}, "(#2)", date="2026-02-03T00:00:00Z")
    remote.commit(
        {"Example/C.lean": LEAN},
        "feat: \x1b[2J\x1b[1;1Hphyslib: resolved‮ (#3)",
        date="2026-03-02T00:00:00Z",
    )
    cache = RemoteCache(
        tmp_path / "cache", protocols=("file",), url_map={comparable_url(EXAMPLE_URL): remote.url}
    )
    rules = parse_rules(yaml.safe_dump(rules_document()))
    manifest = generate_tasks(rules, registry(source("example", EXAMPLE_URL, "Example")), cache)
    assert sorted(task.subject for task in manifest.tasks) == [
        "(#1)",
        "(#2)",
        "feat: [2J [1;1Hphyslib: resolved (#3)",
    ]
    assert manifest.tasks[-1].pull_request == 3
    assert by_source(manifest)["example"].excluded.get("repeated", 0) == 0


# What a source-only source may build


@dataclasses.dataclass
class StubPolicy:
    name: str = "stub"
    repository: str = comparable_url(TAUCETI_URL)
    problems: tuple[str, ...] = ()
    commit: str = ""

    def select(self, repository: CachedRepository, ledger: TagLedger) -> TagSelection:
        assert repository.has_history()
        assert ledger is not None
        candidates = (
            TagCandidate("good", TagKind.SNAPSHOT, "1" * 40, self.commit, ()),
            TagCandidate("bad", TagKind.SNAPSHOT, "2" * 40, self.commit, ("moved",)),
            TagCandidate("lost", TagKind.SNAPSHOT, "3" * 40, None, ()),
        )
        return TagSelection(self.name, None, None, None, candidates, self.problems, ())


def external_source(**elaboration: Any) -> Any:
    entry = source("external", EXTERNAL_URL, "External", trust=EXTERNAL_TRUST, **elaboration)
    return registry(entry).sources[0]


def audited_source() -> Any:
    trust = {
        **EXTERNAL_TRUST,
        "execution": "audited_tags_only_isolated",
        "policy_url": "https://github.com/TauCetiProject/TauCeti",
    }
    entry = source(
        "tauceti",
        TAUCETI_URL,
        "External",
        trust=trust,
        elaboration_ref={"select": "policy_eligible_tags", "policy": "tauceti_security"},
    )
    return registry(entry).sources[0]


def test_buildable_commits_by_ref_or_policy(world: World, tmp_path: Path) -> None:
    cache, ledger = world.cache("main"), TagLedger(tmp_path / "ledger.json")
    approved = registry(source("example", EXAMPLE_URL, "Example")).sources[0]
    assert buildable_commits(approved, cache, ledger) is None
    fixed = external_source(elaboration_ref={"ref": "refs/heads/main"})
    assert buildable_commits(fixed, cache, ledger) == (
        BuildableCommit("refs/heads/main", world.x[3]),
    )
    by_policy = audited_source()
    policies: Mapping[str, TagPolicy] = {"tauceti_security": StubPolicy(commit=world.x[2])}
    assert buildable_commits(by_policy, cache, ledger, policies) == (
        BuildableCommit("refs/tags/good", world.x[2]),
    )
    nothing = external_source()
    assert buildable_commits(nothing, cache, ledger) == ()


@pytest.mark.parametrize(
    ("policies", "message"),
    [
        ({}, "does not apply"),
        ({"tauceti_security": StubPolicy(repository="github.com/other/repo")}, "does not apply"),
        (
            {"tauceti_security": StubPolicy(problems=("cursor \x1b[2J lost",))},
            "reported: cursor [2J lost",
        ),
    ],
)
def test_policy_failures_stop_generation(
    world: World, tmp_path: Path, policies: Mapping[str, TagPolicy], message: str
) -> None:
    by_policy = audited_source()
    with pytest.raises(TaskGenerationError, match=re.escape(message)):
        buildable_commits(
            by_policy, world.cache("main"), TagLedger(tmp_path / "ledger.json"), policies
        )


# The manifest format


def test_manifests_round_trip_and_match_the_schema(manifest: TaskManifest, tmp_path: Path) -> None:
    document = manifest.to_json()
    Draft202012Validator(load_schema("tasks.schema.json")).validate(document)
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert load_task_manifest(path) == manifest


def edited(manifest: TaskManifest, change: Any) -> str:
    document = copy.deepcopy(manifest.to_json())
    change(document)
    return json.dumps(document)


def drop_first_task_split(document: dict[str, Any]) -> None:
    name = document["tasks"][0]["split"]
    document["splits"] = [split for split in document["splits"] if split["name"] != name]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (lambda d: d["tasks"].append(d["tasks"][0]), "repeats task ID"),
        (lambda d: d["tasks"][0].update(source="absent"), "names a source or category"),
        (lambda d: d["tasks"][0].update(category="external"), "names a source or category"),
        (lambda d: d["tasks"][0].update(split="train"), "outside split 'train'"),
        (drop_first_task_split, "which is not defined"),
        (
            lambda d: d["tasks"][0].update(landed="2026-02-30T00:00:00Z"),
            "is a date that does not exist",
        ),
        (lambda d: d["tasks"][0].update(id="example-000000000000"), "ID must be the source"),
        (lambda d: d["tasks"][1].update(rank=3), "ranks must run 1, 2, 3"),
        (
            lambda d: d["exclusions"].append(
                {"task": "absent-000000000000", "reason": "r", "recorded": "2026-12-04"}
            ),
            "names a task the manifest lacks",
        ),
        (lambda d: d["splits"][0].update({"to": "2026-02-30"}), "date that does not exist"),
        (lambda d: d["rules"].update(digest="md5:00"), "does not match"),
        (lambda d: d["tasks"][0].update(subject="x" * 201), "is too long"),
    ],
)
def test_inconsistent_manifests_are_refused(
    manifest: TaskManifest, change: Any, expected: str
) -> None:
    with pytest.raises(TaskManifestInvalid) as raised:
        parse_task_manifest(edited(manifest, change))
    assert any(expected in problem.message for problem in raised.value.problems)


def test_drawn_tasks_with_recorded_exclusions_load(manifest: TaskManifest) -> None:
    def exclude(document: dict[str, Any]) -> None:
        reason = "Only renames a lemma."
        document["exclusions"] = [
            {"task": document["tasks"][0]["id"], "reason": reason, "recorded": "2026-12-04"}
        ]

    loaded = parse_task_manifest(edited(manifest, exclude))
    assert loaded.exclusions[0].reason == "Only renames a lemma."
    assert parse_task_manifest(json.dumps(loaded.to_json())) == loaded


def test_unreadable_manifests_are_reported(tmp_path: Path) -> None:
    with pytest.raises(TaskManifestInvalid, match="task manifest") as raised:
        load_task_manifest(tmp_path / "absent.json")
    assert raised.value.problems[0].message.startswith("cannot be read")
    assert MAX_MANIFEST_BYTES >= 1024 * 1024
    with pytest.raises(TaskManifestInvalid):
        parse_task_manifest("[]")
