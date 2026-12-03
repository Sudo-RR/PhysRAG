from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from pathlib import Path

import pytest

from physrag.policy import POLICIES
from physrag.policy.base import TagKind, TagSelection
from physrag.policy.tauceti_security import TAUCETI_SECURITY, AuditedTagPolicy
from physrag.registry.urls import comparable_url
from physrag.resolve.git import CachedRepository, RemoteCache
from physrag.resolve.ledger import TagLedger
from support.git_remote import LocalRemote

TAUCETI_URL = "https://github.com/TauCetiProject/TauCeti.git"
BOT = "audit-bot@example.test"


def toolchain(version: str) -> dict[str, str | bytes | None]:
    return {"lean-toolchain": f"leanprover/lean4:{version}\n"}


@dataclass
class Upstream:
    remote: LocalRemote
    policy: AuditedTagPolicy
    commits: dict[str, str]
    selection: TagSelection


def open_repository(root: Path, remote: LocalRemote) -> CachedRepository:
    cache = RemoteCache(
        root / "cache", protocols=("file",), url_map={comparable_url(TAUCETI_URL): remote.url}
    )
    return cache.repository(TAUCETI_URL)


@pytest.fixture(scope="module")
def upstream(tmp_path_factory: pytest.TempPathFactory) -> Upstream:
    """main's first-parent history is c0, c1 (the audit bootstrap), c2, c3 (merging a side
    branch), c4 (the audit cursor) and c5. The policy runs once; tests read its verdicts."""
    root = tmp_path_factory.mktemp("policy")
    remote = LocalRemote(root / "tauceti")
    c0 = remote.commit(toolchain("v1.0.0-rc1"), "before the audit")
    c1 = remote.commit({"lean-toolchain": "not a toolchain"}, "audit bootstrap")
    c2 = remote.commit(toolchain("v1.1.0"), "bump to v1.1.0")
    remote.git("checkout", "--quiet", "-b", "side")
    side = remote.commit({"side.txt": "x"}, "side work")
    remote.git("checkout", "--quiet", "main")
    remote.git("merge", "--quiet", "--no-ff", "-m", "merge side", "side")
    c3 = remote.head()
    c4 = remote.commit(toolchain("v1.3.0"), "bump to v1.3.0")
    remote.git("branch", "security-audit", c4)
    c5 = remote.commit(message="not audited yet")

    remote.tag("v1.0.0-rc1", c0)
    remote.tag("main-2026-01-01", c1, tagger_email=BOT)
    remote.tag("v1.0.0", c1)
    remote.tag("v1.1.0", c2)
    remote.tag("v1.2.0", c2)
    remote.tag("main-2026-01-02", side, tagger_email=BOT)
    remote.tag("main-2026-01-03", c4, tagger_email=BOT)
    remote.tag("v1.3.0", c4)
    remote.tag("main-2026-01-04", c4, tagger_email="someone@example.test")
    remote.tag("main-2026-02-30", c4, tagger_email=BOT)
    remote.tag("main-2026-01-05", c4, annotated=False)
    remote.tag("renamed", c4, tagger_email=BOT)
    remote.git("update-ref", "refs/tags/main-2026-01-06", "refs/tags/renamed")
    remote.tag("v1.1.0+patch1", c4)
    remote.tag("v9.9.9", remote.git("rev-parse", f"{c4}^{{tree}}"))
    remote.tag("main-2026-01-07", c5, tagger_email=BOT)

    policy = dataclasses.replace(TAUCETI_SECURITY, bootstrap=c1, snapshot_tagger=BOT)
    selection = policy.select(open_repository(root, remote), TagLedger(root / "ledger.json"))
    commits = {"c0": c0, "c1": c1, "c2": c2, "c3": c3, "c4": c4, "c5": c5, "side": side}
    return Upstream(remote, policy, commits, selection)


def verdicts(selection: TagSelection) -> dict[str, tuple[str, ...]]:
    return {candidate.tag: candidate.reasons for candidate in selection.candidates}


def test_policy_is_registered_for_tau_ceti_only() -> None:
    assert POLICIES["tauceti_security"] is TAUCETI_SECURITY
    assert TAUCETI_SECURITY.repository == comparable_url(TAUCETI_URL)
    assert TAUCETI_SECURITY.cursor == "refs/heads/security-audit"


def test_newest_audited_snapshot_is_selected(upstream: Upstream) -> None:
    selection = upstream.selection
    assert selection.problems == ()
    assert selection.cursor == upstream.commits["c4"]
    assert selection.mainline == upstream.commits["c5"]
    assert selection.selected is not None
    assert (selection.selected.tag, selection.selected.commit) == (
        "main-2026-01-03",
        upstream.commits["c4"],
    )
    assert selection.to_json()["selected"] == "main-2026-01-03"
    assert len(selection.notes) == 2


def test_eligible_tags(upstream: Upstream) -> None:
    eligible = sorted(tag for tag, reasons in verdicts(upstream.selection).items() if not reasons)
    assert eligible == ["main-2026-01-01", "main-2026-01-03", "v1.1.0", "v1.3.0"]


@pytest.mark.parametrize(
    ("tag", "reason"),
    [
        ("v1.0.0-rc1", "before the audit bootstrap"),
        ("v1.0.0", "lean-toolchain is None, not 'leanprover/lean4:v1.0.0'"),
        ("v1.2.0", "lean-toolchain is 'leanprover/lean4:v1.1.0', not 'leanprover/lean4:v1.2.0'"),
        ("main-2026-01-02", "not on main's first-parent history"),
        ("main-2026-01-04", "not created by the security-audit app"),
        ("main-2026-02-30", "names a date that does not exist"),
        ("main-2026-01-05", "lightweight tag"),
        ("main-2026-01-06", "its tag object is named 'renamed'"),
        ("v1.1.0+patch1", "name is neither"),
        ("v9.9.9", "points at a tree, not a commit"),
        ("v9.9.9", "does not point at a commit"),
        ("main-2026-01-07", "at or behind the audit cursor"),
    ],
)
def test_each_rule_refuses_its_tag(upstream: Upstream, tag: str, reason: str) -> None:
    reasons = verdicts(upstream.selection)[tag]
    assert any(reason in message for message in reasons), reasons


def test_tag_kinds(upstream: Upstream) -> None:
    kinds = {candidate.tag: candidate.kind for candidate in upstream.selection.candidates}
    assert kinds["v1.1.0+patch1"] is TagKind.OTHER
    assert kinds["main-2026-01-03"] is TagKind.SNAPSHOT
    assert kinds["v1.3.0"] is TagKind.TOOLCHAIN


def test_unknown_bootstrap_is_a_problem(tmp_path: Path, upstream: Upstream) -> None:
    policy = dataclasses.replace(upstream.policy, bootstrap="f" * 40)
    selection = policy.select(open_repository(tmp_path, upstream.remote), TagLedger(tmp_path / "l"))
    assert any("audit bootstrap ffffffffffff is not on" in p for p in selection.problems)
    assert selection.selected is None


def small_upstream(root: Path) -> tuple[LocalRemote, AuditedTagPolicy, str, str]:
    remote = LocalRemote(root / "tauceti")
    first = remote.commit(toolchain("v1.0.0"))
    second = remote.commit(message="second")
    remote.git("branch", "security-audit", second)
    policy = dataclasses.replace(TAUCETI_SECURITY, bootstrap=first, snapshot_tagger=BOT)
    return remote, policy, first, second


def test_a_tag_that_moves_is_refused(tmp_path: Path) -> None:
    remote, policy, first, second = small_upstream(tmp_path)
    remote.tag("main-2026-01-02", second, tagger_email=BOT)
    remote.tag("v1.0.0", first)
    ledger = TagLedger(tmp_path / "ledger.json")
    repository = open_repository(tmp_path, remote)
    assert policy.select(repository, ledger).selected is not None

    remote.tag("main-2026-01-02", first, tagger_email=BOT)
    selection = policy.select(repository, ledger)
    reasons = verdicts(selection)["main-2026-01-02"]
    assert any(reason.startswith("moved: first seen") for reason in reasons)
    assert selection.selected is not None
    assert selection.selected.tag == "v1.0.0"


def test_cursor_off_the_mainline_makes_every_tag_ineligible(tmp_path: Path) -> None:
    remote = LocalRemote(tmp_path / "tauceti")
    base = remote.commit(toolchain("v1.0.0"))
    remote.git("checkout", "--quiet", "-b", "security-audit")
    off_main = remote.commit(message="never merged")
    remote.git("checkout", "--quiet", "main")
    remote.commit(message="main moves on")
    remote.tag("main-2026-01-01", off_main, tagger_email=BOT)
    policy = dataclasses.replace(TAUCETI_SECURITY, bootstrap=base, snapshot_tagger=BOT)

    selection = policy.select(open_repository(tmp_path, remote), TagLedger(tmp_path / "l.json"))
    assert selection.selected is None
    assert any("not on refs/heads/main's first-parent history" in p for p in selection.problems)
    assert "no tag is eligible" in selection.problems


def test_missing_cursor_is_a_problem(tmp_path: Path) -> None:
    remote = LocalRemote(tmp_path / "tauceti")
    remote.commit()
    selection = TAUCETI_SECURITY.select(
        open_repository(tmp_path, remote), TagLedger(tmp_path / "l.json")
    )
    assert selection.problems == ("refs/heads/security-audit not found on the remote",)
    assert selection.candidates == ()
    assert selection.cursor is None
