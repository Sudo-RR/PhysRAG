"""External reuse tasks: the set-aside share, reference commits, labels and the draw."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.benchmark.common import load_schema
from physrag.benchmark.labels import ReuseLabels, parse_labels
from physrag.benchmark.rules import Rules, parse_rules
from physrag.benchmark.tasks import (
    BuildableCommit,
    LabellingCandidate,
    LabellingStatus,
    Reuse,
    TaskGenerationError,
    TaskManifest,
    TaskManifestInvalid,
    generate_tasks,
    is_set_aside,
    order_key,
    parse_task_manifest,
)
from physrag.registry.loader import parse_registry
from physrag.registry.models import Registry
from physrag.registry.urls import comparable_url
from physrag.resolve.git import RemoteCache
from support.benchmark import registry_document, rules_document
from support.benchmark import source_entry as source
from support.git_remote import LocalRemote

SEED = "test-seed-0001"
EXAMPLE_URL = "https://github.com/example/Example.git"
EXTERNAL_URL = "https://github.com/example/External.git"
MIRROR_URL = "https://github.com/example/Mirror.git"
LEAN = "theorem t : True := trivial\n"
EXTERNAL_TRUST = {"source": "external", "head": "source_only", "execution": "isolated"}
MODULE = "External.Basic"


def registry(*sources: dict[str, Any]) -> Registry:
    return parse_registry(yaml.safe_dump(registry_document(*sources)))


def make_rules(categories: dict[str, str] | None = None, **reuse: Any) -> Rules:
    document = rules_document()
    document["tasks"]["categories"] = categories or {"example": "physics", "external": "external"}
    document["tasks"]["draw"] = {"development": 2, "test": 3}
    document["tasks"]["draw_by_category"] = {"external": {"development": 3, "test": 2}}
    document["tasks"]["external_reuse"] = {
        "category": "external",
        "sources": ["example"],
        "reference": "external",
        "set_aside_percent": 50,
        **reuse,
    }
    return parse_rules(yaml.safe_dump(document))


def make_labels(*entries: tuple[str, bool], reference: str = "external") -> ReuseLabels:
    return parse_labels(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "reference": reference,
                "labels": [
                    {
                        "task": task,
                        "relevant": relevant,
                        "modules": [MODULE] if relevant else [],
                        "note": "A test label.",
                        "labelled_by": "Tester",
                        "labelled_on": "2026-12-04",
                    }
                    for task, relevant in entries
                ],
            }
        )
    )


def task_id(commit: str) -> str:
    return f"example-{commit[:12]}"


def aside(commit: str) -> bool:
    return is_set_aside(SEED, "example", commit, 50)


class World:
    """``example`` (approved, physics) lends a seeded half of its tasks to the external
    category. ``external`` (source text only) supplies external tasks of its own and is the
    reference. ``mirror`` is the same repository, registered as an approved source."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.example = LocalRemote(root / "example")
        self.external = LocalRemote(root / "external")
        self.dates: dict[str, str] = {}
        self.parent: dict[str, str] = {}
        previous = self.commit(self.example, "Example.lean", "initial", "2025-12-15")
        self.splits: dict[str, list[str]] = {}
        days = {
            "train": ["01-10", "01-12", "01-14"],
            "development": [f"02-{n:02}" for n in range(2, 10)],
            "test": [f"03-{n:02}" for n in range(2, 12)],
        }
        for name, dates in days.items():
            self.splits[name] = []
            for date in dates:
                number = len(self.dates)
                commit = self.commit(
                    self.example, f"Example/T{number}.lean", f"feat: t{number}", f"2026-{date}"
                )
                self.parent[commit] = previous
                self.splits[name].append(commit)
                previous = commit
        # The reference starts after every training task's parent landed.
        self.x = [
            self.commit(self.external, f"External/X{n}.lean", f"feat: x{n}", f"2026-{date}")
            for n, date in enumerate(["01-20", "02-01", "02-05", "03-01", "03-06"])
        ]

    def commit(self, remote: LocalRemote, path: str, subject: str, date: str) -> str:
        commit = remote.commit({path: LEAN}, subject, date=f"{date}T00:00:00Z")
        self.dates[commit] = date
        return commit

    def reference_for(self, commit: str) -> str | None:
        """The newest reference commit landed no later than the commit's parent."""
        older = [x for x in self.x if self.dates[x] <= self.dates[self.parent[commit]]]
        return older[-1] if older else None

    def buildable_for(self, reference: str, buildable: set[str]) -> str | None:
        older = [x for x in self.x[: self.x.index(reference) + 1] if x in buildable]
        return older[-1] if older else None

    @property
    def url_map(self) -> dict[str, str]:
        return {
            comparable_url(EXAMPLE_URL): self.example.url,
            comparable_url(EXTERNAL_URL): self.external.url,
            comparable_url(MIRROR_URL): self.external.url,
        }

    def registry(self, *, mirror: bool = True) -> Registry:
        return registry(
            source("example", EXAMPLE_URL, "Example"),
            source(
                "external",
                EXTERNAL_URL,
                "External",
                trust=EXTERNAL_TRUST,
                elaboration_ref={"ref": "refs/heads/main"},
            ),
            source("mirror", MIRROR_URL, "External", enabled=mirror),
        )

    def generate(self, rules: Rules | None = None, **kwargs: Any) -> TaskManifest:
        buildable = (BuildableCommit("x0", self.x[0]), BuildableCommit("x2", self.x[2]))
        kwargs.setdefault("buildable", {"external": buildable})
        registry = kwargs.pop("registry", None) or self.registry()
        cache = RemoteCache(self.root / "history", protocols=("file",), url_map=self.url_map)
        return generate_tasks(rules or make_rules(), registry, cache, **kwargs)

    def group(self, split: str, own: list[str]) -> list[tuple[str, str]]:
        """The external category's candidates in a split, in seeded order: the external
        source's own eligible tasks and the set-aside example tasks."""
        pairs = [("external", commit) for commit in own]
        pairs += [("example", commit) for commit in self.splits[split] if aside(commit)]
        return sorted(pairs, key=lambda pair: order_key(SEED, *pair))


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return World(tmp_path_factory.mktemp("reuse"))


@pytest.fixture(scope="module")
def manifest(world: World) -> TaskManifest:
    return world.generate()


def statuses(manifest: TaskManifest) -> dict[str, LabellingStatus]:
    assert manifest.external_reuse is not None
    return {status.split: status for status in manifest.external_reuse.splits}


def drawn(manifest: TaskManifest, category: str, split: str) -> list[str]:
    return [
        task.commit for task in manifest.tasks if (task.category, task.split) == (category, split)
    ]


def labellable(world: World, split: str) -> list[str]:
    """The set-aside example tasks of a split that have a reference, in seeded order."""
    group = world.group(split, [])
    return [task_id(commit) for _, commit in group if world.reference_for(commit)]


def test_the_world_has_what_the_tests_need(world: World) -> None:
    for name in ("development", "test"):
        kinds = {aside(commit) for commit in world.splits[name]}
        assert kinds == {True, False}, name
    assert any(aside(commit) for commit in world.splits["train"])
    assert len(labellable(world, "development")) >= 3
    # Some set-aside development tasks read the reference at x1, which may not be built.
    assert any(
        world.reference_for(c) == world.x[1] for c in world.splits["development"] if aside(c)
    )


def test_set_aside_tasks_leave_their_own_category(world: World, manifest: TaskManifest) -> None:
    summaries = {summary.id: summary for summary in manifest.sources}
    for name, commits in world.splits.items():
        assert summaries["example"].eligible[name] == len(commits)
        assert summaries["example"].set_aside[name] == sum(map(aside, commits))
    assert summaries["external"].set_aside == {"train": 0, "development": 0, "test": 0}
    for name, wanted in (("development", 2), ("test", 3)):
        kept = [commit for commit in world.splits[name] if not aside(commit)]
        assert (
            drawn(manifest, "physics", name)
            == sorted(kept, key=lambda c: order_key(SEED, "example", c))[:wanted]
        )


def test_the_reuse_draw_stops_at_the_first_unlabelled_task(
    world: World, manifest: TaskManifest
) -> None:
    group = world.group("development", [world.x[1]])
    queue = labellable(world, "development")
    stop = next(i for i, (_, commit) in enumerate(group) if task_id(commit) == queue[0])
    # Before it, only the external source's own tasks are drawn.
    assert drawn(manifest, "external", "development") == [
        commit for kind, commit in group[:stop] if kind == "external"
    ]
    status = statuses(manifest)["development"]
    without = [c for c in world.splits["development"] if aside(c) and not world.reference_for(c)]
    assert status == LabellingStatus(
        split="development",
        wanted=3,
        drawn=len(drawn(manifest, "external", "development")),
        set_aside=sum(map(aside, world.splits["development"])),
        without_reference=len(without),
        labelled=0,
        relevant=0,
        next=status.next,
    )
    assert [entry.task for entry in status.next] == queue


def test_queued_tasks_carry_their_reference_commits(world: World, manifest: TaskManifest) -> None:
    built = {world.x[0], world.x[2]}
    entries = [entry for status in statuses(manifest).values() for entry in status.next]
    assert entries
    for entry in entries:
        reference = world.reference_for(entry.commit)
        assert reference is not None
        assert entry == LabellingCandidate(
            task=task_id(entry.commit),
            commit=entry.commit,
            parent=world.parent[entry.commit],
            landed=f"{world.dates[entry.commit]}T00:00:00Z",
            subject=entry.subject,
            roots=("Example",),
            reference_commit=reference,
            buildable_reference=world.buildable_for(reference, built),
        )
    assert manifest.external_reuse is not None
    assert manifest.external_reuse.reference_head == world.x[-1]


def test_training_tasks_predate_the_reference(world: World, manifest: TaskManifest) -> None:
    train = statuses(manifest)["train"]
    assert train.wanted == train.drawn == 0
    assert train.set_aside == train.without_reference == sum(map(aside, world.splits["train"]))
    assert train.next == ()


def test_labels_are_followed_in_order(world: World) -> None:
    queue = labellable(world, "development")
    labelled = world.generate(labels=make_labels((queue[0], True), (queue[1], False)))
    status = statuses(labelled)["development"]
    assert (status.labelled, status.relevant, status.next[0].task) == (2, 1, queue[2])
    group = world.group("development", [world.x[1]])
    stop = next(i for i, (_, commit) in enumerate(group) if task_id(commit) == queue[2])
    expected = [c for kind, c in group[:stop] if kind == "external" or task_id(c) == queue[0]]
    assert drawn(labelled, "external", "development") == expected
    ranks = [t.rank for t in labelled.tasks if (t.category, t.split) == ("external", "development")]
    assert ranks == list(range(1, len(expected) + 1))
    reused = next(task for task in labelled.tasks if task.reuse is not None)
    first = statuses(world.generate())["development"].next[0]
    assert (reused.id, reused.source, reused.category, reused.split) == (
        queue[0],
        "example",
        "external",
        "development",
    )
    assert reused.reuse == Reuse(
        "external", first.reference_commit, first.buildable_reference, (MODULE,)
    )
    assert labelled.external_reuse is not None
    assert labelled.external_reuse.labels is not None
    assert labelled.external_reuse.unused_labels == ()


def test_enough_relevant_labels_fill_the_draw(world: World) -> None:
    queue = labellable(world, "test")
    group = world.group("test", [world.x[3]])
    # The last task waiting comes after the two drawn, so it needs no label.
    assert [task_id(commit) for _, commit in group[2:]][-1] == queue[-1]
    labelled = world.generate(labels=make_labels(*((task, True) for task in queue[:-1])))
    status = statuses(labelled)["test"]
    assert (status.drawn, status.labelled, status.relevant, status.next) == (
        2,
        len(queue) - 1,
        len(queue) - 1,
        (),
    )
    assert drawn(labelled, "external", "test") == [commit for _, commit in group[:2]]


def test_labels_that_name_no_labellable_task_are_reported(world: World) -> None:
    kept = next(c for c in world.splits["development"] if not aside(c))
    early = next(c for c in world.splits["train"] if aside(c))
    tasks = [task_id(kept), task_id(early), "example-000000000000"]
    labelled = world.generate(labels=make_labels(*((task, True) for task in tasks)))
    assert labelled.external_reuse is not None
    assert labelled.external_reuse.unused_labels == tuple(tasks)
    assert all(status.labelled == 0 for status in labelled.external_reuse.splits)


def test_a_reference_commit_may_have_no_buildable_ancestor(world: World) -> None:
    only_x2 = {"external": (BuildableCommit("x2", world.x[2]),)}
    status = statuses(world.generate(buildable=only_x2))["development"]
    found = {entry.reference_commit: entry.buildable_reference for entry in status.next}
    assert found[world.x[1]] is None
    assert all(
        built == world.buildable_for(reference, {world.x[2]}) for reference, built in found.items()
    )


def test_a_reference_outside_the_categories_is_read_on_its_own(world: World) -> None:
    rules = make_rules({"example": "physics"}, reference="mirror")
    manifest = world.generate(rules)
    assert [summary.id for summary in manifest.sources] == ["example"]
    assert manifest.external_reuse is not None
    assert manifest.external_reuse.reference_head == world.x[-1]
    queue = statuses(manifest)["development"].next
    # An approved reference may be built at any commit.
    assert all(entry.buildable_reference == entry.reference_commit for entry in queue)
    labelled = world.generate(rules, labels=make_labels((queue[0].task, True), reference="mirror"))
    reused = next(task for task in labelled.tasks if task.reuse is not None)
    assert reused.reuse == Reuse(
        "mirror", queue[0].reference_commit, queue[0].reference_commit, (MODULE,)
    )
    pinned = world.generate(rules, heads={"mirror": world.x[2]})
    assert pinned.external_reuse is not None
    assert pinned.external_reuse.reference_head == world.x[2]
    assert {entry.reference_commit for entry in statuses(pinned)["test"].next} == {world.x[2]}


@pytest.mark.parametrize(
    ("rules", "labels", "mirror", "message"),
    [
        (None, make_labels(reference="mirror"), True, "judge mirror material, the rules external"),
        (
            parse_rules(yaml.safe_dump(rules_document())),
            make_labels(),
            True,
            "labels were given, but the rules have no external_reuse",
        ),
        (make_rules(reference="absent"), None, True, "the registry lacks: ['absent']"),
        (make_rules(reference="mirror"), None, False, "disabled sources: ['mirror']"),
    ],
)
def test_the_reference_and_labels_must_match_the_rules(
    world: World, rules: Rules | None, labels: ReuseLabels | None, mirror: bool, message: str
) -> None:
    with pytest.raises(TaskGenerationError, match=message.replace("[", r"\[")):
        world.generate(rules, labels=labels, registry=world.registry(mirror=mirror))


def test_the_reference_commit_is_the_first_walking_back_that_landed_in_time(
    tmp_path: Path,
) -> None:
    reference, example = LocalRemote(tmp_path / "reference"), LocalRemote(tmp_path / "example")
    dates: dict[str, str] = {}
    r = []
    # r2 was committed after r1 but carries an earlier date, as a rebase can leave it.
    for n, date in enumerate(["01-20", "02-10", "02-05", "03-01"]):
        commit = reference.commit(
            {f"External/R{n}.lean": LEAN}, f"r{n}", date=f"2026-{date}T00:00:00Z"
        )
        r.append(commit)
    previous = example.commit({"Example.lean": LEAN}, "initial", date="2025-12-15T00:00:00Z")
    dates[previous] = "2025-12-15"
    parents = {}
    for n, date in enumerate(["02-02", "02-06", "02-08", "02-12", "02-14", "02-16", "02-18"]):
        commit = example.commit(
            {f"Example/E{n}.lean": LEAN}, f"e{n}", date=f"2026-{date}T00:00:00Z"
        )
        dates[commit], parents[commit], previous = f"2026-{date}", previous, commit
    url_map = {
        comparable_url(EXAMPLE_URL): example.url,
        comparable_url(MIRROR_URL): reference.url,
    }
    manifest = generate_tasks(
        make_rules({"example": "physics"}, reference="mirror", set_aside_percent=99),
        registry(
            source("example", EXAMPLE_URL, "Example"), source("mirror", MIRROR_URL, "External")
        ),
        RemoteCache(tmp_path / "cache", protocols=("file",), url_map=url_map),
    )
    found = {
        dates[parents[entry.commit]]: entry.reference_commit
        for entry in statuses(manifest)["development"].next
    }
    # Walking back from r3: r2 is the first landed by 2026-02-12, so r1 is never chosen.
    expected = {"2026-02-12": r[2], "2026-02-06": r[2], "2026-02-02": r[0], "2025-12-15": None}
    assert found
    assert all(found[parent] == expected.get(parent, r[2]) for parent in found)
    assert "2026-02-12" in found or "2026-02-14" in found


def test_set_aside_takes_about_the_share_asked() -> None:
    commits = [hashlib.sha256(str(n).encode()).hexdigest()[:40] for n in range(2000)]
    for percent, low, high in ((1, 5, 40), (50, 900, 1100), (99, 1960, 1995)):
        chosen = sum(is_set_aside(SEED, "physlib", commit, percent) for commit in commits)
        assert low <= chosen <= high, percent
    assert is_set_aside(SEED, "physlib", commits[0], 50) == is_set_aside(
        SEED, "physlib", commits[0], 50
    )


# The manifest format


@pytest.fixture(scope="module")
def labelled(world: World) -> TaskManifest:
    queue = labellable(world, "development")
    return world.generate(labels=make_labels((queue[0], True), (queue[1], False)))


def test_reuse_manifests_round_trip_and_match_the_schema(labelled: TaskManifest) -> None:
    document = labelled.to_json()
    Draft202012Validator(load_schema("tasks.schema.json")).validate(document)
    assert parse_task_manifest(json.dumps(document)) == labelled


def reused_index(document: dict[str, Any]) -> int:
    return next(i for i, task in enumerate(document["tasks"]) if task["reuse"] is not None)


def edit_reused(**changes: Any) -> Any:
    return lambda d: d["tasks"][reused_index(d)].update(changes)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: d["tasks"][reused_index(d)]["reuse"].update(reference="mirror"),
            "does not match",
        ),
        (lambda d: d.update(external_reuse=None), "does not match"),
        (lambda d: d["external_reuse"].update(sources=["external"]), "does not match"),
        (edit_reused(category="physics"), "does not match"),
        (edit_reused(source="absent", id="absent-" + "0" * 12), "names a source or category"),
    ],
)
def test_inconsistent_reuse_tasks_are_refused(
    labelled: TaskManifest, change: Any, message: str
) -> None:
    document = copy.deepcopy(labelled.to_json())
    change(document)
    with pytest.raises(TaskManifestInvalid) as raised:
        parse_task_manifest(json.dumps(document))
    assert any(message in problem.message for problem in raised.value.problems)
