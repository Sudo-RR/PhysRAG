"""``tauceti_security``: which Tau Ceti tags PhysRAG may build (SPECIFICATION §2.1, §9.1).

It follows Tau Ceti's own rules in SECURITY.md and docs/toolchain-tags.md, as read on
3 December 2026. A tag is eligible only if all of these hold:

- It is annotated, its tag object still carries its name, and it points at a commit.
- It has not moved since PhysRAG first saw it (see :mod:`physrag.resolve.ledger`).
- Its commit lies on the first-parent history of the security-audit cursor, and the cursor
  lies on ``main``'s first-parent history: "on main's first-parent history at or behind
  the cursor".
- Its commit is the audit bootstrap or later. History before the bootstrap had one static
  audit of that snapshot, so earlier tags (``v4.33.0-rc1`` to ``v4.35.0-rc3``) are not covered.
- A nightly snapshot ``main-YYYY-MM-DD`` names a real date and was created by the
  security-audit GitHub App. The tag attests its nightly build. PhysRAG does not re-check
  that, because it would need Tau Ceti's CI records.
- A toolchain tag ``vX`` has ``leanprover/lean4:vX`` in ``lean-toolchain`` at its commit.

The newest eligible commit, the one closest to the cursor, is selected. The constants at
the bottom are trust settings: changing them is a human decision (SPECIFICATION §9.2).
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from typing import Final

from physrag.policy.base import TagCandidate, TagKind, TagSelection
from physrag.registry.urls import comparable_url
from physrag.resolve.git import CachedRepository, GitError
from physrag.resolve.lake import TOOLCHAIN_MAX_BYTES, LakeFormatError, parse_toolchain
from physrag.resolve.ledger import TagLedger

SNAPSHOT_TAG: Final = re.compile(r"^main-([0-9]{4})-([0-9]{2})-([0-9]{2})$")
TOOLCHAIN_TAG: Final = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(-rc[0-9]+)?$")
NOTES: Final = (
    "Nightly verification is attested by each snapshot tag; PhysRAG does not re-check "
    "Tau Ceti's CI records.",
    "Moved tags are detected against PhysRAG's first sighting of each tag; a move before "
    "that cannot be detected.",
)


def _local(ref: str) -> str:
    return "refs/physrag/" + ref.removeprefix("refs/")


def _kind(tag: str) -> TagKind:
    if SNAPSHOT_TAG.fullmatch(tag):
        return TagKind.SNAPSHOT
    if TOOLCHAIN_TAG.fullmatch(tag):
        return TagKind.TOOLCHAIN
    return TagKind.OTHER


def _is_real_date(match: re.Match[str]) -> bool:
    try:
        datetime.date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class AuditedTagPolicy:
    """Tags at or behind an audit cursor on a mainline's first-parent history."""

    name: str
    repository: str
    mainline: str
    cursor: str
    bootstrap: str
    snapshot_tagger: str
    toolchain_prefix: str = "leanprover/lean4:"

    def select(self, repository: CachedRepository, ledger: TagLedger) -> TagSelection:
        remote = repository.list_remote(
            [self.mainline, self.cursor, "refs/tags/main-*", "refs/tags/v*"]
        )
        missing = [ref for ref in (self.mainline, self.cursor) if ref not in remote]
        if missing:
            return TagSelection(
                policy=self.name,
                mainline=None,
                cursor=None,
                selected=None,
                candidates=(),
                problems=(f"{' and '.join(missing)} not found on the remote",),
                notes=NOTES,
            )
        tags = sorted(
            name.removeprefix("refs/tags/")
            for name in remote
            if name.startswith("refs/tags/") and not name.endswith("^{}")
        )
        refs = [self.mainline, self.cursor, *(f"refs/tags/{tag}" for tag in tags)]
        repository.fetch([f"+{ref}:{_local(ref)}" for ref in refs], history=True)
        mainline = repository.peel(_local(self.mainline))
        cursor = repository.peel(_local(self.cursor))

        problems: list[str] = []
        position: dict[str, int] = {}
        if cursor in set(repository.first_parent_history(mainline)):
            history = repository.first_parent_history(cursor)
            position = {commit: index for index, commit in enumerate(history)}
        else:
            problems.append(
                f"the audit cursor {cursor[:12]} is not on {self.mainline}'s first-parent history"
            )
        bootstrap = position.get(self.bootstrap)
        if position and bootstrap is None:
            problems.append(
                f"the audit bootstrap {self.bootstrap[:12]} is not on the cursor's history"
            )

        candidates = tuple(
            self._judge(repository, ledger, tag, position, bootstrap) for tag in tags
        )
        selected = min(
            (candidate for candidate in candidates if candidate.eligible),
            key=lambda c: (position[c.commit or ""], c.kind is not TagKind.SNAPSHOT, c.tag),
            default=None,
        )
        if selected is None:
            problems.append("no tag is eligible")
        return TagSelection(
            policy=self.name,
            mainline=mainline,
            cursor=cursor,
            selected=selected,
            candidates=candidates,
            problems=tuple(problems),
            notes=NOTES,
        )

    def _judge(
        self,
        repository: CachedRepository,
        ledger: TagLedger,
        tag: str,
        position: dict[str, int],
        bootstrap: int | None,
    ) -> TagCandidate:
        local = _local(f"refs/tags/{tag}")
        object_id = repository.rev_parse(local)
        kind = _kind(tag)
        reasons: list[str] = []
        if kind is TagKind.OTHER:
            reasons.append("name is neither main-YYYY-MM-DD nor vX.Y.Z[-rcN]")
        snapshot = SNAPSHOT_TAG.fullmatch(tag)
        if snapshot is not None and not _is_real_date(snapshot):
            reasons.append("names a date that does not exist")
        first_seen = ledger.first_seen(self.repository, tag)
        if first_seen is not None and first_seen != object_id:
            reasons.append(f"moved: first seen as object {first_seen[:12]}")
        ledger.record(self.repository, tag, object_id)

        if repository.object_type(object_id) != "tag":
            reasons.append("lightweight tag; audited tags are annotated")
        else:
            header = repository.read_tag(object_id)
            if header.name != tag:
                reasons.append(f"its tag object is named {header.name!r}")
            if header.target_type != "commit":
                reasons.append(f"points at a {header.target_type}, not a commit")
            if kind is TagKind.SNAPSHOT and header.tagger_email != self.snapshot_tagger:
                reasons.append("not created by the security-audit app")

        try:
            commit: str | None = repository.peel(local)
        except GitError:
            commit = None
            reasons.append("does not point at a commit")
        index = position.get(commit or "")
        if index is None:
            reasons.append("not on main's first-parent history at or behind the audit cursor")
        elif bootstrap is None or index > bootstrap:
            reasons.append(f"before the audit bootstrap {self.bootstrap[:12]}")

        if kind is TagKind.TOOLCHAIN and not reasons and commit is not None:
            expected = self.toolchain_prefix + tag
            try:
                data = repository.read_file(commit, "lean-toolchain", max_bytes=TOOLCHAIN_MAX_BYTES)
                found: str | None = parse_toolchain(data or b"")
            except (GitError, LakeFormatError):
                found = None
            if found != expected:
                reasons.append(f"lean-toolchain is {found!r}, not {expected!r}")
        return TagCandidate(
            tag=tag, kind=kind, object_id=object_id, commit=commit, reasons=tuple(reasons)
        )


TAUCETI_SECURITY: Final = AuditedTagPolicy(
    name="tauceti_security",
    repository=comparable_url("https://github.com/TauCetiProject/TauCeti.git"),
    mainline="refs/heads/main",
    cursor="refs/heads/security-audit",
    bootstrap="8eecb48e9b51da99ca119f190a64ca43c100795b",
    snapshot_tagger="358966927+tauceti-security-audit[bot]@users.noreply.github.com",
)
