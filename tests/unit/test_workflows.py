"""CI workflows keep the protections SPECIFICATION §11.2 requires (threat model T21, T22)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml"))
PINNED = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}")
# The one job whose token may write: it publishes the scheduled rebuild's index as a
# release (ADR 0005, decision 4).
WRITERS = {
    ("rebuild.yml", "publish"): {"contents": "write"},
    # Starts the rebuild when PhyslibFrontier moves; it checks out and runs nothing.
    ("watch-frontier.yml", "watch"): {"contents": "read", "actions": "write"},
    # Starts the rebuild again after a publish, if Frontier moved; it checks out nothing.
    ("rebuild.yml", "chain"): {"contents": "read", "actions": "write"},
}


def load(path: Path) -> dict[Any, Any]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def steps(workflow: dict[Any, Any]) -> list[dict[str, Any]]:
    return [step for job in workflow["jobs"].values() for step in job.get("steps", [])]


def test_there_are_workflows_to_check() -> None:
    assert {"ci.yml", "resolve.yml"} <= {path.name for path in WORKFLOWS}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_pull_requests_never_run_with_privileged_triggers(path: Path) -> None:
    # YAML 1.1 reads the key "on" as True.
    triggers = load(path)[True]
    assert "pull_request_target" not in triggers
    assert "workflow_run" not in triggers


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_the_token_is_read_only(path: Path) -> None:
    workflow = load(path)
    assert workflow["permissions"] == {"contents": "read"}
    for name, job in workflow["jobs"].items():
        if (path.name, name) in WRITERS:
            assert job["permissions"] == WRITERS[path.name, name]
        else:
            assert set(job.get("permissions", {}).values()) <= {"read", "none"}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_actions_are_pinned_by_commit(path: Path) -> None:
    actions = [step["uses"] for step in steps(load(path)) if "uses" in step]
    assert actions
    assert [action for action in actions if not PINNED.fullmatch(action)] == []


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_checkout_does_not_keep_credentials(path: Path) -> None:
    checkouts = [s for s in steps(load(path)) if s.get("uses", "").startswith("actions/checkout@")]
    # The watcher checks out nothing, so it has no credentials to keep.
    assert checkouts or path.name == "watch-frontier.yml"
    assert all(step.get("with", {}).get("persist-credentials") is False for step in checkouts)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_workflows_use_no_secrets(path: Path) -> None:
    assert "secrets." not in path.read_text(encoding="utf-8")


SCHEDULED = [path for path in WORKFLOWS if "schedule" in load(path)[True]]


@pytest.mark.parametrize("path", SCHEDULED, ids=lambda path: path.name)
def test_scheduled_workflows_run_only_on_their_schedule_or_by_hand(path: Path) -> None:
    workflow = load(path)
    # No pull request or push starts one, so no change can run before it is merged.
    assert set(workflow[True]) <= {"schedule", "workflow_dispatch"}
    # Runs queue: a cancelled update would throw its work away.
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert all(0 < job["timeout-minutes"] <= 360 for job in workflow["jobs"].values())


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_downloads_are_checked_against_a_digest(path: Path) -> None:
    for step in steps(load(path)):
        # A line with no address of this machine isn't a call to a server the job started.
        lines = step.get("run", "").replace("\\\n", " ").splitlines()
        if any("curl " in line and "http://127.0.0.1" not in line for line in lines):
            assert "sha256sum -c" in step["run"], step.get("name")


def test_the_rebuild_is_scheduled() -> None:
    assert [path.name for path in SCHEDULED] == ["rebuild.yml", "watch-frontier.yml"]


def test_the_watcher_watches_the_registered_frontier_and_runs_nothing() -> None:
    root = Path(__file__).resolve().parents[2]
    sources = yaml.safe_load((root / "config" / "sources.yaml").read_text(encoding="utf-8"))
    frontier = next(s for s in sources["sources"] if s["id"] == "frontier")
    watch = load(root / ".github" / "workflows" / "watch-frontier.yml")["jobs"]["watch"]
    env = watch["steps"][0]["env"]
    assert (env["URL"], env["REF"]) == (frontier["url"], frontier["ref"])
    actions = [step["uses"].split("@")[0] for step in watch["steps"] if "uses" in step]
    assert actions == ["actions/cache/restore", "actions/cache/save"]
    started = [step["run"] for step in watch["steps"] if "gh workflow run" in step.get("run", "")]
    assert len(started) == 1
    assert "gh workflow run rebuild.yml " in started[0]


def test_the_chain_waits_after_a_publish_and_runs_nothing() -> None:
    root = Path(__file__).resolve().parents[2]
    sources = yaml.safe_load((root / "config" / "sources.yaml").read_text(encoding="utf-8"))
    frontier = next(s for s in sources["sources"] if s["id"] == "frontier")
    chain = load(root / ".github" / "workflows" / "rebuild.yml")["jobs"]["chain"]
    # Only after a successful publish, so a failed or unchanged rebuild ends the chain.
    assert chain["needs"] == "publish"
    assert chain["if"] == "needs.publish.result == 'success'"
    env = chain["steps"][0]["env"]
    assert (env["URL"], env["REF"]) == (frontier["url"], frontier["ref"])
    assert chain["steps"][0]["run"].splitlines()[1] == "sleep 1800"
    assert not [step for step in chain["steps"] if "uses" in step]
    started = [step["run"] for step in chain["steps"] if "gh workflow run" in step.get("run", "")]
    assert len(started) == 1
    assert "gh workflow run rebuild.yml " in started[0]


def test_the_job_that_publishes_runs_nothing_from_the_repository() -> None:
    workflow = load(WORKFLOWS[[path.name for path in WORKFLOWS].index("rebuild.yml")])
    publish = workflow["jobs"]["publish"]
    # Only after the rebuild job made a new index, only on the default branch, and only
    # while a maintainer has turned publishing on.
    assert publish["needs"] == "rebuild"
    assert publish["if"] == (
        "needs.rebuild.outputs.status == 'updated' && github.ref == 'refs/heads/main'"
        " && vars.PUBLISH_INDEX == 'true'"
    )
    # It takes the packaged index from the rebuild job, then runs only shell and gh: no
    # checkout, no uv, no Python and no PhysRAG code.
    actions = [step["uses"].split("@")[0] for step in publish["steps"] if "uses" in step]
    assert actions == ["actions/download-artifact"]
    scripts = "\n".join(step.get("run", "") for step in publish["steps"])
    for word in ("uv ", "python", "pip ", "physrag ", "git ", "curl ", "wget ", "source "):
        assert word not in scripts
    # Only the token reaches its scripts; nothing comes from inputs a run started by hand sets.
    assert "inputs." not in str(publish)
    # The tag and the files it uploads are checked before anything is published.
    assert "^index-[0-9]{8}T[0-9]{12}Z$" in scripts
    assert "not an index file" in scripts
