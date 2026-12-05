"""Candidate historical tasks from Git history (SPECIFICATION §10.1).

For each source the rules name, PhysRAG walks the first-parent history of the source's
tracked ref. Every commit landed inside a split is a candidate task: its first parent is
the frozen pre-change revision, and the commit is one accepted reference implementation.
A candidate is excluded for the first of these reasons that applies:

- ``no_parent``: a root commit has no pre-change revision.
- ``automated_author``: the author's name matches ``exclude_authors``.
- ``excluded_subject``: the subject starts with a pattern in ``exclude_subjects``.
- ``environment_change``: it changes the toolchain or the dependency lock, so its
  parent's dependency graph is not the one the change was made against.
- ``no_lean_change``: it adds or modifies no Lean file under the source's roots.
- ``too_broad``: it changes more than ``max_lean_files`` Lean files under the roots.
- ``unaudited_parent``: the source's head is source text only (Tau Ceti) and the parent is
  not a commit PhysRAG may build. Such a task must not be built (§10.1, §9.1).
- ``reverted``: a commit in the window reverts it.
- ``repeated``: its subject repeats an earlier candidate's, in any source. Such a near
  duplicate could leak one task into another split.

What remains is eligible. In each category and split, eligible tasks are ordered by the
SHA-256 of the rules' seed, the source and the commit, and the first ``draw_for(category,
split)`` are drawn. Drawing more later extends the list and changes nothing already drawn.

When the rules have an ``external_reuse`` section, a seeded share of the eligible tasks of
its sources (Physlib) is set aside: drawn neither for their own category nor at all unless a
person labels them. Each set-aside task gets a reference commit, the newest commit of the
reference source (Tau Ceti) landed no later than the task's parent. The reuse category is
drawn in seeded order from its own sources' tasks and the set-aside ones together; a
set-aside task labelled relevant is drawn, one labelled not relevant is passed over, and the
first one with no label stops the draw. The manifest lists the tasks that wait for a label.

Only Git runs here, and it reads commits and trees: never file contents, never upstream code.
"""

from __future__ import annotations

import bisect
import datetime
import hashlib
import itertools
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, cast

from physrag import __version__
from physrag.benchmark.common import clean, root_module, validator
from physrag.benchmark.labels import ReuseLabel, ReuseLabels
from physrag.benchmark.rules import ExternalReuse, Rules, Split
from physrag.documents import DocumentInvalid, check_document, parse_json, read_text
from physrag.policy import POLICIES
from physrag.policy.base import TagPolicy
from physrag.registry.checks import Problem
from physrag.registry.models import FixedRef, HeadHandling, PolicyTagSelector, Registry, Source
from physrag.registry.urls import comparable_url
from physrag.resolve.git import CachedRepository, CommitInfo, RemoteCache
from physrag.resolve.ledger import TagLedger

KIND: Final = "historical-task-candidates"
MANIFEST_SCHEMA_VERSION: Final = 1
SCHEMA: Final = "tasks.schema.json"
WHAT: Final = "task manifest"
MAX_MANIFEST_BYTES: Final = 16 * 1024 * 1024
# How many tasks waiting for a label the manifest lists, per split.
QUEUE_LENGTH: Final = 25
_CHUNK: Final = 2000
_NO_PARENT: Final = datetime.datetime.min.replace(tzinfo=datetime.UTC)
_PULL_REQUEST: Final = re.compile(r"\(#([0-9]{1,7})\)$|^Merge pull request #([0-9]{1,7})\b")
_PULL_REQUEST_SUFFIX: Final = re.compile(r"(?:\s*\(#[0-9]+\))+\s*$")
_REVERT_SUBJECT: Final = re.compile(r'Revert "(.*)"', re.IGNORECASE)


class TaskGenerationError(Exception):
    """The candidates cannot be listed as the rules ask."""


class TaskManifestInvalid(DocumentInvalid):
    def __init__(self, problems: Sequence[Problem]) -> None:
        super().__init__(problems, WHAT)


class Exclusion(StrEnum):
    NO_PARENT = "no_parent"
    AUTOMATED_AUTHOR = "automated_author"
    EXCLUDED_SUBJECT = "excluded_subject"
    ENVIRONMENT_CHANGE = "environment_change"
    NO_LEAN_CHANGE = "no_lean_change"
    TOO_BROAD = "too_broad"
    UNAUDITED_PARENT = "unaudited_parent"
    REVERTED = "reverted"
    REPEATED = "repeated"


@dataclass(frozen=True, slots=True)
class BuildableCommit:
    """A commit PhysRAG may build for a source-only source, and the ref that allows it."""

    ref: str
    commit: str

    def to_json(self) -> dict[str, str]:
        return {"ref": self.ref, "commit": self.commit}


@dataclass(frozen=True, slots=True)
class Reuse:
    """The label that makes a task from another category an external reuse task."""

    reference: str
    reference_commit: str
    buildable_reference: str | None
    modules: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        return {
            "reference": self.reference,
            "reference_commit": self.reference_commit,
            "buildable_reference": self.buildable_reference,
            "modules": list(self.modules),
        }


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    source: str
    category: str
    split: str
    rank: int
    commit: str
    parent: str
    landed: str
    pull_request: int | None
    subject: str
    roots: tuple[str, ...]
    added: int
    modified: int
    deleted: int
    reuse: Reuse | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.id,
            "source": self.source,
            "category": self.category,
            "split": self.split,
            "rank": self.rank,
            "commit": self.commit,
            "parent": self.parent,
            "landed": self.landed,
            "pull_request": self.pull_request,
            "subject": self.subject,
            "roots": list(self.roots),
            "lean_files": {"added": self.added, "modified": self.modified, "deleted": self.deleted},
            "reuse": None if self.reuse is None else self.reuse.to_json(),
        }


@dataclass(frozen=True, slots=True)
class LabellingCandidate:
    """A set-aside task waiting for a label, with the reference commit a labeller reads."""

    task: str
    commit: str
    parent: str
    landed: str
    subject: str
    roots: tuple[str, ...]
    reference_commit: str
    buildable_reference: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "task": self.task,
            "commit": self.commit,
            "parent": self.parent,
            "landed": self.landed,
            "subject": self.subject,
            "roots": list(self.roots),
            "reference_commit": self.reference_commit,
            "buildable_reference": self.buildable_reference,
        }


@dataclass(frozen=True, slots=True)
class LabellingStatus:
    """How far labelling has got in one split of the external reuse category."""

    split: str
    wanted: int
    drawn: int
    set_aside: int
    without_reference: int
    labelled: int
    relevant: int
    next: tuple[LabellingCandidate, ...]

    def to_json(self) -> dict[str, object]:
        return {
            "split": self.split,
            "wanted": self.wanted,
            "drawn": self.drawn,
            "set_aside": self.set_aside,
            "without_reference": self.without_reference,
            "labelled": self.labelled,
            "relevant": self.relevant,
            "next": [candidate.to_json() for candidate in self.next],
        }


@dataclass(frozen=True, slots=True)
class ExternalReuseSummary:
    category: str
    sources: tuple[str, ...]
    reference: str
    reference_head: str
    set_aside_percent: int
    labels: str | None
    splits: tuple[LabellingStatus, ...]
    unused_labels: tuple[str, ...]

    def to_json(self) -> dict[str, object]:
        return {
            "category": self.category,
            "sources": list(self.sources),
            "reference": self.reference,
            "reference_head": self.reference_head,
            "set_aside_percent": self.set_aside_percent,
            "labels": self.labels,
            "splits": [status.to_json() for status in self.splits],
            "unused_labels": list(self.unused_labels),
        }


@dataclass(frozen=True, slots=True)
class SourceSummary:
    id: str
    url: str
    ref: str
    head: str
    category: str
    buildable_parents: tuple[BuildableCommit, ...] | None
    commits: int
    eligible: Mapping[str, int]
    set_aside: Mapping[str, int]
    excluded: Mapping[str, int]

    def to_json(self) -> dict[str, object]:
        return {
            "id": self.id,
            "url": self.url,
            "ref": self.ref,
            "head": self.head,
            "category": self.category,
            "buildable_parents": (
                None
                if self.buildable_parents is None
                else [commit.to_json() for commit in self.buildable_parents]
            ),
            "commits": self.commits,
            "eligible": dict(self.eligible),
            "set_aside": dict(self.set_aside),
            "excluded": dict(self.excluded),
        }


@dataclass(frozen=True, slots=True)
class RecordedExclusion:
    """A drawn task a human ruled out, with the reason, recorded before results are seen."""

    task: str
    reason: str
    recorded: str

    def to_json(self) -> dict[str, str]:
        return {"task": self.task, "reason": self.reason, "recorded": self.recorded}


@dataclass(frozen=True, slots=True)
class TaskManifest:
    generator: str
    rules_version: int
    rules_status: str
    rules_digest: str
    splits: tuple[Split, ...]
    sources: tuple[SourceSummary, ...]
    tasks: tuple[Task, ...]
    exclusions: tuple[RecordedExclusion, ...] = ()
    external_reuse: ExternalReuseSummary | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "kind": KIND,
            "generator": self.generator,
            "rules": {
                "version": self.rules_version,
                "status": self.rules_status,
                "digest": self.rules_digest,
            },
            "splits": [split.to_json() for split in self.splits],
            "sources": [source.to_json() for source in self.sources],
            "tasks": [task.to_json() for task in self.tasks],
            "exclusions": [exclusion.to_json() for exclusion in self.exclusions],
            "external_reuse": (
                None if self.external_reuse is None else self.external_reuse.to_json()
            ),
        }


def normalized_subject(subject: str) -> str:
    """The subject without trailing pull request numbers, case or spacing: equal for the
    same change landed twice."""
    return " ".join(_PULL_REQUEST_SUFFIX.sub("", subject).casefold().split())


def pull_request(subject: str) -> int | None:
    match = _PULL_REQUEST.search(subject)
    if match is None:
        return None
    return int(match[1] or match[2])


def order_key(seed: str, source: str, commit: str) -> str:
    return hashlib.sha256(f"{seed}\0{source}\0{commit}".encode()).hexdigest()


def is_set_aside(seed: str, source: str, commit: str, percent: int) -> bool:
    """Whether the rules set this candidate aside for external reuse labelling. It depends
    on nothing but the seed and the commit: not on the heads read or the numbers drawn."""
    digest = hashlib.sha256(f"{seed}\0set-aside\0{source}\0{commit}".encode()).digest()
    return int.from_bytes(digest[:4]) * 100 < percent * 2**32


def buildable_commits(
    source: Source,
    cache: RemoteCache,
    ledger: TagLedger,
    policies: Mapping[str, TagPolicy] = POLICIES,
) -> tuple[BuildableCommit, ...] | None:
    """The commits of a source-only source that PhysRAG may build, by its elaboration ref,
    or None when the source's head may be built, so any parent may."""
    if source.trust.head is HeadHandling.ELABORATE:
        return None
    match source.elaboration_ref:
        case FixedRef(ref=ref):
            return (BuildableCommit(ref, cache.repository(source.url).resolve_ref(ref)),)
        case PolicyTagSelector(policy=name):
            policy = policies.get(name)
            if policy is None or policy.repository != comparable_url(source.url):
                raise TaskGenerationError(f"{source.id}: policy {name!r} does not apply to it")
            repository = cache.repository(source.url)
            repository.resolve_ref(source.ref, history=True)
            selection = policy.select(repository, ledger)
            if selection.problems:
                found = "; ".join(clean(problem) for problem in selection.problems)
                raise TaskGenerationError(f"{source.id}: policy {name} reported: {found}")
            return tuple(
                BuildableCommit(f"refs/tags/{candidate.tag}", candidate.commit)
                for candidate in selection.candidates
                if candidate.eligible and candidate.commit
            )
        case _:
            return ()


@dataclass(slots=True)
class _Candidate:
    source_index: int
    source: Source
    category: str
    split: str
    info: CommitInfo
    position: int
    parent_committed: datetime.datetime = _NO_PARENT
    roots: tuple[str, ...] = ()
    added: int = 0
    modified: int = 0
    deleted: int = 0
    exclusion: Exclusion | None = None
    set_aside: bool = False

    @property
    def task_id(self) -> str:
        return f"{self.source.id}-{self.info.id[:12]}"


@dataclass(slots=True)
class _SourceHistory:
    source: Source
    category: str
    head: str
    buildable: tuple[BuildableCommit, ...] | None
    candidates: list[_Candidate] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Reference:
    """The reference source's first-parent history, newest first, ready for lookups."""

    head: str
    commits: list[str]
    # Minus the oldest committer time seen so far: never decreasing, so it can be bisected.
    floors: list[int]
    # Positions of the commits PhysRAG may build, oldest last; None when any may be built.
    buildable: list[int] | None

    def commit_for(self, moment: datetime.datetime) -> int | None:
        """The position of the newest commit landed no later than ``moment``: the first,
        walking back, whose committer date is no later. None when there is none."""
        index = bisect.bisect_left(self.floors, -int(moment.timestamp()))
        return index if index < len(self.commits) else None

    def buildable_at(self, index: int) -> str | None:
        """The newest buildable commit at or before position ``index`` in history."""
        if self.buildable is None:
            return self.commits[index]
        found = bisect.bisect_left(self.buildable, index)
        return self.commits[self.buildable[found]] if found < len(self.buildable) else None


def _chunks[T](items: Sequence[T]) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


def _read_history(repository: CachedRepository, head: str) -> list[CommitInfo]:
    """The commits on ``head``'s first-parent chain, newest first, as far as fetched."""
    history = repository.first_parent_history(head)
    return [info for chunk in _chunks(history) for info in repository.read_commits(chunk)]


def _allowed(
    source: Source, buildable: Mapping[str, tuple[BuildableCommit, ...]] | None
) -> tuple[BuildableCommit, ...] | None:
    if source.trust.head is HeadHandling.SOURCE_ONLY:
        return (buildable or {}).get(source.id, ())
    return None


def _reference(
    repository: CachedRepository, head_ref: str, buildable: tuple[BuildableCommit, ...] | None
) -> _Reference:
    head = repository.fetch_history(head_ref)
    infos = _read_history(repository, head)
    commits = [info.id for info in infos]
    stamps = (int(info.committed.timestamp()) for info in infos)
    positions = {commit: index for index, commit in enumerate(commits)}
    return _Reference(
        head=head,
        commits=commits,
        floors=[-oldest for oldest in itertools.accumulate(stamps, min)],
        buildable=(
            None
            if buildable is None
            else sorted(positions[c.commit] for c in buildable if c.commit in positions)
        ),
    )


def _classify(
    candidate: _Candidate,
    changes: Sequence[tuple[str, str]],
    rules: Rules,
    allowed_parents: frozenset[str] | None,
) -> None:
    info, source, task_rules = candidate.info, candidate.source, rules.tasks
    prefix = f"{source.subdirectory}/" if source.subdirectory else ""
    environment = {prefix + name for name in task_rules.environment_files}
    roots: set[str] = set()
    for status, path in changes:
        module = root_module(source, path)
        if module is None:
            continue
        roots.add(module)
        if status == "A":
            candidate.added += 1
        elif status == "D":
            candidate.deleted += 1
        else:
            candidate.modified += 1
    candidate.roots = tuple(sorted(roots))

    if not info.parents:
        candidate.exclusion = Exclusion.NO_PARENT
    elif any(pattern.search(info.author) for pattern in task_rules.exclude_authors):
        candidate.exclusion = Exclusion.AUTOMATED_AUTHOR
    elif any(pattern.match(info.subject) for pattern in task_rules.exclude_subjects):
        candidate.exclusion = Exclusion.EXCLUDED_SUBJECT
    elif any(path in environment for _, path in changes):
        candidate.exclusion = Exclusion.ENVIRONMENT_CHANGE
    elif candidate.added + candidate.modified == 0:
        candidate.exclusion = Exclusion.NO_LEAN_CHANGE
    elif candidate.added + candidate.modified + candidate.deleted > task_rules.max_lean_files:
        candidate.exclusion = Exclusion.TOO_BROAD
    elif allowed_parents is not None and info.parents[0] not in allowed_parents:
        candidate.exclusion = Exclusion.UNAUDITED_PARENT


def _walk(
    index: int,
    source: Source,
    rules: Rules,
    cache: RemoteCache,
    head_ref: str,
    buildable: tuple[BuildableCommit, ...] | None,
) -> _SourceHistory:
    repository = cache.repository(source.url)
    head = repository.fetch_history_since(head_ref, rules.start)
    oldest_first = _read_history(repository, head)[::-1]
    walked = _SourceHistory(source, rules.tasks.categories[source.id], head, buildable)
    for position, info in enumerate(oldest_first):
        split = rules.split_for(info.committed.date())
        if split is not None:
            # A first-parent chain: the commit before a candidate is its first parent. The
            # oldest commit fetched lands before every split, unless it is a root commit.
            parent = oldest_first[position - 1].committed if position else _NO_PARENT
            walked.candidates.append(
                _Candidate(index, source, walked.category, split.name, info, position, parent)
            )

    pairs = [(c.info.id, c.info.parents[0]) for c in walked.candidates if c.info.parents]
    changes: dict[str, list[tuple[str, str]]] = {}
    for chunk in _chunks(pairs):
        changes.update(repository.changed_files(chunk))
    allowed = None if buildable is None else frozenset(commit.commit for commit in buildable)
    for candidate in walked.candidates:
        _classify(candidate, changes.get(candidate.info.id, []), rules, allowed)

    reverted_commits = {commit for c in walked.candidates for commit in c.info.reverts}
    reverted_subjects = {
        normalized_subject(match[1])
        for c in walked.candidates
        if (match := _REVERT_SUBJECT.match(c.info.subject))
    }
    for candidate in walked.candidates:
        if candidate.exclusion is None and (
            candidate.info.id in reverted_commits
            or normalized_subject(candidate.info.subject) in reverted_subjects
        ):
            candidate.exclusion = Exclusion.REVERTED
    return walked


def _landed(info: CommitInfo) -> str:
    return info.committed.isoformat(timespec="seconds").replace("+00:00", "Z")


def _task(candidate: _Candidate, category: str, rank: int, reuse: Reuse | None) -> Task:
    info = candidate.info
    subject = clean(info.subject)
    return Task(
        id=candidate.task_id,
        source=candidate.source.id,
        category=category,
        split=candidate.split,
        rank=rank,
        commit=info.id,
        parent=info.parents[0],
        landed=_landed(info),
        pull_request=pull_request(subject),
        subject=subject,
        roots=candidate.roots,
        added=candidate.added,
        modified=candidate.modified,
        deleted=candidate.deleted,
        reuse=reuse,
    )


@dataclass(slots=True)
class _Labelling:
    """Draws the external reuse category of one split and records how far labelling got."""

    rules: ExternalReuse
    reference: _Reference
    labels: Mapping[str, ReuseLabel]
    labellable: set[str] = field(default_factory=set)

    def draw(
        self, split: str, group: list[_Candidate], wanted: int
    ) -> tuple[list[tuple[_Candidate, Reuse | None]], LabellingStatus]:
        """Walk the group in seeded order. A task of the category's own sources is drawn; a
        set-aside task is drawn only if labelled relevant. Drawing stops at the first
        set-aside task with no label, so no label can be left out to suit a result."""
        drawn: list[tuple[_Candidate, Reuse | None]] = []
        queue: list[LabellingCandidate] = []
        set_aside = without_reference = labelled = relevant = 0
        stopped = False
        for candidate in group:
            full = stopped or len(drawn) >= wanted
            if not candidate.set_aside:
                if not full:
                    drawn.append((candidate, None))
                continue
            set_aside += 1
            index = self.reference.commit_for(candidate.parent_committed)
            if index is None:
                without_reference += 1
                continue
            self.labellable.add(candidate.task_id)
            label = self.labels.get(candidate.task_id)
            if label is None:
                stopped = stopped or not full
                if stopped and len(queue) < QUEUE_LENGTH:
                    queue.append(self._queued(candidate, index))
                continue
            labelled += 1
            relevant += label.relevant
            if label.relevant and not full:
                drawn.append((candidate, self._reuse(index, label)))
        status = LabellingStatus(
            split=split,
            wanted=wanted,
            drawn=len(drawn),
            set_aside=set_aside,
            without_reference=without_reference,
            labelled=labelled,
            relevant=relevant,
            next=tuple(queue),
        )
        return drawn, status

    def _reuse(self, index: int, label: ReuseLabel) -> Reuse:
        return Reuse(
            reference=self.rules.reference,
            reference_commit=self.reference.commits[index],
            buildable_reference=self.reference.buildable_at(index),
            modules=label.modules,
        )

    def _queued(self, candidate: _Candidate, index: int) -> LabellingCandidate:
        info = candidate.info
        return LabellingCandidate(
            task=candidate.task_id,
            commit=info.id,
            parent=info.parents[0],
            landed=_landed(info),
            subject=clean(info.subject),
            roots=candidate.roots,
            reference_commit=self.reference.commits[index],
            buildable_reference=self.reference.buildable_at(index),
        )


def _check_sources(rules: Rules, registry: Registry, heads: Mapping[str, str]) -> dict[str, Source]:
    by_id = {source.id: source for source in registry.sources}
    used = set(rules.tasks.categories)
    if rules.tasks.external_reuse is not None:
        used.add(rules.tasks.external_reuse.reference)
    unknown = sorted(used - set(by_id))
    if unknown:
        raise TaskGenerationError(f"the rules name sources the registry lacks: {unknown}")
    disabled = sorted(source for source in used if not by_id[source].enabled)
    if disabled:
        raise TaskGenerationError(f"the rules name disabled sources: {disabled}")
    unpinned = sorted(set(heads) - used)
    if unpinned:
        raise TaskGenerationError(f"pins name sources the rules do not use: {unpinned}")
    return by_id


def _check_labels(reuse: ExternalReuse | None, labels: ReuseLabels | None) -> None:
    if labels is None:
        return
    if reuse is None:
        raise TaskGenerationError("labels were given, but the rules have no external_reuse")
    if labels.reference != reuse.reference:
        raise TaskGenerationError(
            f"the labels judge {labels.reference} material, the rules {reuse.reference}"
        )


def generate_tasks(
    rules: Rules,
    registry: Registry,
    cache: RemoteCache,
    *,
    heads: Mapping[str, str] | None = None,
    buildable: Mapping[str, tuple[BuildableCommit, ...]] | None = None,
    labels: ReuseLabels | None = None,
) -> TaskManifest:
    """List and draw candidate tasks. ``cache`` must be used for nothing else, because the
    history fetch makes its clones shallow. ``heads`` pins a source to a commit or ref
    instead of its tracked ref. ``buildable`` gives each source-only source the commits it
    may build (see :func:`buildable_commits`); a source missing from it may build none.
    ``labels`` are the external reuse labels, when the rules have an external_reuse
    section; without them, drawing that category stops at the first set-aside task."""
    heads = heads or {}
    by_id = _check_sources(rules, registry, heads)
    reuse = rules.tasks.external_reuse
    _check_labels(reuse, labels)

    sources = [source for source in registry.sources if source.id in rules.tasks.categories]
    walks = []
    for index, source in enumerate(sources):
        head_ref = heads.get(source.id, source.ref)
        walks.append(_walk(index, source, rules, cache, head_ref, _allowed(source, buildable)))

    remaining = sorted(
        (c for walk in walks for c in walk.candidates if c.exclusion is None),
        key=lambda c: (c.info.committed, c.source_index, c.position),
    )
    seen: set[str] = set()
    for candidate in remaining:
        subject = normalized_subject(candidate.info.subject)
        if subject in seen:
            candidate.exclusion = Exclusion.REPEATED
        elif subject:
            seen.add(subject)

    labelling = None
    if reuse is not None:
        for candidate in remaining:
            if candidate.exclusion is None and candidate.source.id in reuse.sources:
                candidate.set_aside = is_set_aside(
                    rules.seed, candidate.source.id, candidate.info.id, reuse.set_aside_percent
                )
        # The reference is read at the head its own walk used, if it was walked, so the two
        # agree even if its branch moves in between.
        walked = {walk.source.id: walk.head for walk in walks}
        reference = by_id[reuse.reference]
        head_ref = walked.get(reference.id, heads.get(reference.id, reference.ref))
        repository = cache.repository(reference.url)
        labelling = _Labelling(
            reuse,
            _reference(repository, head_ref, _allowed(reference, buildable)),
            {} if labels is None else labels.by_task(),
        )

    groups: dict[tuple[str, str], list[_Candidate]] = {}
    for candidate in remaining:
        if candidate.exclusion is None:
            category = candidate.category
            if reuse is not None and candidate.set_aside:
                category = reuse.category
            groups.setdefault((category, candidate.split), []).append(candidate)
    split_names = [split.name for split in rules.splits]
    tasks = []
    statuses = []
    for category in rules.tasks.drawn_categories:
        for split in split_names:
            group = sorted(
                groups.get((category, split), []),
                key=lambda c: order_key(rules.seed, c.source.id, c.info.id),
            )
            wanted = rules.tasks.draw_for(category, split)
            drawn: list[tuple[_Candidate, Reuse | None]]
            if labelling is not None and category == labelling.rules.category:
                drawn, status = labelling.draw(split, group, wanted)
                statuses.append(status)
            else:
                drawn = [(candidate, None) for candidate in group[:wanted]]
            tasks += [
                _task(candidate, category, rank, reuse_label)
                for rank, (candidate, reuse_label) in enumerate(drawn, start=1)
            ]

    summaries = []
    for walk in walks:
        eligible = dict.fromkeys(split_names, 0)
        set_aside = dict.fromkeys(split_names, 0)
        excluded = dict.fromkeys((str(reason) for reason in Exclusion), 0)
        for candidate in walk.candidates:
            if candidate.exclusion is None:
                eligible[candidate.split] += 1
                set_aside[candidate.split] += candidate.set_aside
            else:
                excluded[candidate.exclusion] += 1
        summaries.append(
            SourceSummary(
                id=walk.source.id,
                url=walk.source.url,
                ref=walk.source.ref,
                head=walk.head,
                category=walk.category,
                buildable_parents=walk.buildable,
                commits=len(walk.candidates),
                eligible=eligible,
                set_aside=set_aside,
                excluded=excluded,
            )
        )
    external = None
    if labelling is not None:
        external = ExternalReuseSummary(
            category=labelling.rules.category,
            sources=labelling.rules.sources,
            reference=labelling.rules.reference,
            reference_head=labelling.reference.head,
            set_aside_percent=labelling.rules.set_aside_percent,
            labels=None if labels is None else labels.digest,
            splits=tuple(statuses),
            unused_labels=tuple(
                task for task in labelling.labels if task not in labelling.labellable
            ),
        )
    return TaskManifest(
        generator=f"physrag {__version__}",
        rules_version=rules.version,
        rules_status=str(rules.status),
        rules_digest=rules.digest,
        splits=rules.splits,
        sources=tuple(summaries),
        tasks=tuple(tasks),
        external_reuse=external,
    )


def _queued(raw: Mapping[str, Any]) -> LabellingCandidate:
    return LabellingCandidate(
        task=raw["task"],
        commit=raw["commit"],
        parent=raw["parent"],
        landed=raw["landed"],
        subject=raw["subject"],
        roots=tuple(raw["roots"]),
        reference_commit=raw["reference_commit"],
        buildable_reference=raw["buildable_reference"],
    )


def _external(raw: Mapping[str, Any] | None) -> ExternalReuseSummary | None:
    if raw is None:
        return None
    return ExternalReuseSummary(
        category=raw["category"],
        sources=tuple(raw["sources"]),
        reference=raw["reference"],
        reference_head=raw["reference_head"],
        set_aside_percent=raw["set_aside_percent"],
        labels=raw["labels"],
        splits=tuple(
            LabellingStatus(
                split=status["split"],
                wanted=status["wanted"],
                drawn=status["drawn"],
                set_aside=status["set_aside"],
                without_reference=status["without_reference"],
                labelled=status["labelled"],
                relevant=status["relevant"],
                next=tuple(_queued(entry) for entry in status["next"]),
            )
            for status in raw["splits"]
        ),
        unused_labels=tuple(raw["unused_labels"]),
    )


def _reuse(raw: Mapping[str, Any] | None) -> Reuse | None:
    if raw is None:
        return None
    return Reuse(
        reference=raw["reference"],
        reference_commit=raw["reference_commit"],
        buildable_reference=raw["buildable_reference"],
        modules=tuple(raw["modules"]),
    )


def _manifest(raw: Mapping[str, Any]) -> TaskManifest:
    return TaskManifest(
        generator=raw["generator"],
        rules_version=raw["rules"]["version"],
        rules_status=raw["rules"]["status"],
        rules_digest=raw["rules"]["digest"],
        splits=tuple(
            Split(
                split["name"],
                datetime.date.fromisoformat(split["from"]),
                datetime.date.fromisoformat(split["to"]),
            )
            for split in raw["splits"]
        ),
        sources=tuple(
            SourceSummary(
                id=source["id"],
                url=source["url"],
                ref=source["ref"],
                head=source["head"],
                category=source["category"],
                buildable_parents=(
                    None
                    if source["buildable_parents"] is None
                    else tuple(
                        BuildableCommit(entry["ref"], entry["commit"])
                        for entry in source["buildable_parents"]
                    )
                ),
                commits=source["commits"],
                eligible=dict(source["eligible"]),
                set_aside=dict(source["set_aside"]),
                excluded=dict(source["excluded"]),
            )
            for source in raw["sources"]
        ),
        tasks=tuple(
            Task(
                id=task["id"],
                source=task["source"],
                category=task["category"],
                split=task["split"],
                rank=task["rank"],
                commit=task["commit"],
                parent=task["parent"],
                landed=task["landed"],
                pull_request=task["pull_request"],
                subject=task["subject"],
                roots=tuple(task["roots"]),
                added=task["lean_files"]["added"],
                modified=task["lean_files"]["modified"],
                deleted=task["lean_files"]["deleted"],
                reuse=_reuse(task["reuse"]),
            )
            for task in raw["tasks"]
        ),
        exclusions=tuple(
            RecordedExclusion(entry["task"], entry["reason"], entry["recorded"])
            for entry in raw["exclusions"]
        ),
        external_reuse=_external(raw["external_reuse"]),
    )


def _split_problems(task: Task, split: Split | None, where: str) -> list[Problem]:
    if split is None:
        return [Problem(where, f"names split {task.split!r}, which is not defined")]
    try:
        day = datetime.date.fromisoformat(task.landed[:10])
    except ValueError:
        return [Problem(f"{where}.landed", "is a date that does not exist")]
    if not split.contains(day):
        return [Problem(where, f"landed on {day}, outside split {split.name!r}")]
    return []


def _category_problems(
    task: Task, source: SourceSummary | None, external: ExternalReuseSummary | None, where: str
) -> list[Problem]:
    if source is None or (task.reuse is None and source.category != task.category):
        return [Problem(where, "names a source or category the manifest lacks")]
    if task.reuse is not None and (
        external is None
        or task.source not in external.sources
        or task.category != external.category
        or task.reuse.reference != external.reference
    ):
        return [Problem(f"{where}.reuse", "does not match the manifest's external_reuse")]
    return []


def _consistency_problems(manifest: TaskManifest) -> list[Problem]:
    problems = []
    sources = {source.id: source for source in manifest.sources}
    splits = {split.name: split for split in manifest.splits}
    ids = set()
    ranks: dict[tuple[str, str], list[int]] = {}
    for index, task in enumerate(manifest.tasks):
        where = f"tasks[{index}]"
        if task.id in ids:
            problems.append(Problem(where, f"repeats task ID {task.id}"))
        ids.add(task.id)
        problems.extend(
            _category_problems(task, sources.get(task.source), manifest.external_reuse, where)
        )
        problems.extend(_split_problems(task, splits.get(task.split), where))
        if task.id != f"{task.source}-{task.commit[:12]}":
            problems.append(
                Problem(where, "ID must be the source and the commit's first 12 digits")
            )
        ranks.setdefault((task.category, task.split), []).append(task.rank)
    for (category, split), found in ranks.items():
        if found != list(range(1, len(found) + 1)):
            problems.append(Problem("tasks", f"{category} {split} ranks must run 1, 2, 3, …"))
    for index, exclusion in enumerate(manifest.exclusions):
        if exclusion.task not in ids:
            problems.append(Problem(f"exclusions[{index}]", "names a task the manifest lacks"))
    return problems


def parse_task_manifest(text: str) -> TaskManifest:
    """Parse and check a task manifest; raise :class:`TaskManifestInvalid` on any problem."""
    try:
        document = parse_json(text, WHAT)
        check_document(document, validator(SCHEMA), WHAT)
    except DocumentInvalid as invalid:
        raise TaskManifestInvalid(invalid.problems) from None
    try:
        manifest = _manifest(cast("Mapping[str, Any]", document))
    except ValueError:
        raise TaskManifestInvalid([Problem("splits", "has a date that does not exist")]) from None
    problems = _consistency_problems(manifest)
    if problems:
        raise TaskManifestInvalid(problems)
    return manifest


def load_task_manifest(path: Path) -> TaskManifest:
    try:
        text = read_text(path, MAX_MANIFEST_BYTES, WHAT)
    except DocumentInvalid as invalid:
        raise TaskManifestInvalid(invalid.problems) from None
    return parse_task_manifest(text)
