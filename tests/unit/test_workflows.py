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
    # Asks GitHub for an identity token, exchanged for a Hugging Face token for one dataset.
    ("hf-upload-measure.yml", "measure"): {"contents": "read", "id-token": "write"},
    # Publishes the rebuild's index on Hugging Face the same way (ADR 0009).
    ("rebuild.yml", "publish-hf"): {"contents": "read", "id-token": "write"},
    # Publishes an index already made, or rolls back to one, by hand (ADR 0009, decision 7).
    ("rebuild.yml", "republish-hf"): {"contents": "read", "id-token": "write"},
    # Tags the index the daily check passed, and squashes monthly (ADR 0009, decision 6).
    ("rebuild.yml", "stable-hf"): {"contents": "read", "id-token": "write"},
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
    # The watcher uses no actions at all, only the runner's git, gh and jq.
    assert actions or path.name == "watch-frontier.yml"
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
    assert not [step for step in watch["steps"] if "uses" in step]
    started = [step["run"] for step in watch["steps"] if "gh workflow run" in step.get("run", "")]
    # The loop starts the rebuild; the last step starts the watcher's next run.
    assert len(started) == 2
    assert "gh workflow run rebuild.yml " in started[0]
    assert started[1].startswith("gh workflow run watch-frontier.yml ")
    # The next run starts after a failure too, but not after a cancel.
    assert watch["steps"][1]["if"] == "success() || failure()"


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


def test_the_hugging_face_publish_runs_only_the_locked_client_on_the_checked_index() -> None:
    from physrag.api.cli import DEFAULT_INDEX_DATASET

    jobs = load(WORKFLOWS[[path.name for path in WORKFLOWS].index("rebuild.yml")])["jobs"]
    publish = jobs["publish-hf"]
    # Under exactly the GitHub release's conditions, after the same rebuild.
    assert publish["needs"] == "rebuild"
    assert publish["if"] == jobs["publish"]["if"]
    actions = [step["uses"].split("@")[0] for step in publish["steps"] if "uses" in step]
    assert actions == ["actions/checkout", "astral-sh/setup-uv", "actions/download-artifact"]
    scripts = "\n".join(step.get("run", "") for step in publish["steps"])
    for word in ("python", "pip ", "physrag ", "curl ", "wget ", "source ", "uv run"):
        assert word not in scripts
    assert "--no-install-project" in scripts
    assert "inputs." not in str(publish)
    assert "^index-[0-9]{8}T[0-9]{12}Z$" in scripts
    assert "not an index file" in scripts
    env = publish["steps"][-1]["env"]
    assert env["DATASET"] == DEFAULT_INDEX_DATASET
    assert env["HF_OIDC_RESOURCE"] == f"datasets/{DEFAULT_INDEX_DATASET}"


def test_the_hugging_face_maintenance_runs_only_by_hand_or_daily_and_writes_only_after_checks() -> (
    None
):
    from physrag.api.cli import DEFAULT_INDEX_DATASET

    workflow = load(WORKFLOWS[[path.name for path in WORKFLOWS].index("rebuild.yml")])
    jobs = workflow["jobs"]
    daily = "41 3 * * *"
    assert {"cron": daily} in workflow[True]["schedule"]
    # The daily schedule and the hand-started options replace the rebuild, never join it.
    assert f"github.event.schedule != '{daily}'" in jobs["rebuild"]["if"]
    assert "!inputs.maintain" in jobs["rebuild"]["if"]
    assert "(inputs.publish_index || '') == ''" in jobs["rebuild"]["if"]
    assert jobs["health-hf"]["if"] == f"github.event.schedule == '{daily}' || inputs.maintain"

    republish, health, stable = jobs["republish-hf"], jobs["health-hf"], jobs["stable-hf"]
    for job in (republish, stable):
        assert "github.ref == 'refs/heads/main'" in job["if"]
        assert "vars.PUBLISH_INDEX == 'true'" in job["if"]
        actions = [step["uses"].split("@")[0] for step in job["steps"] if "uses" in step]
        assert actions == ["actions/checkout", "astral-sh/setup-uv"]
        scripts = "\n".join(step.get("run", "") for step in job["steps"])
        assert "--no-install-project" in scripts
        for word in ("physrag ", "uv run", "pip ", "${{"):
            assert word not in scripts
        env = job["steps"][-1]["env"]
        assert env["DATASET"] == DEFAULT_INDEX_DATASET
        assert env["HF_OIDC_RESOURCE"] == f"datasets/{DEFAULT_INDEX_DATASET}"

    # The input reaches the script only through the environment, and must name an index.
    step = republish["steps"][-1]
    assert step["env"]["INDEX"] == "${{ inputs.publish_index }}"
    assert "^index-[0-9]{8}T[0-9]{12}Z$" in step["run"]
    assert "not an index file" in step["run"]
    assert "sha256sum -c" in step["run"]

    # The check can only read, and reads Hugging Face with no fallback to GitHub releases.
    assert health["permissions"] == {"contents": "read"}
    checked = "\n".join(step.get("run", "") for step in health["steps"])
    assert "--revision main" in checked
    assert "--ranked " in checked
    assert "--combined" in checked
    # The stable tag only after the check passed; the client runs isolated from the checkout.
    assert stable["needs"] == "health-hf"
    assert "needs.health-hf.result == 'success'" in stable["if"]
    assert '.venv/bin/python" -I' in stable["steps"][-1]["run"]


def test_the_watcher_starts_the_daily_check_by_the_name_the_rebuild_gives_it() -> None:
    root = Path(__file__).resolve().parents[2] / ".github" / "workflows"
    loop = load(root / "watch-frontier.yml")["jobs"]["watch"]["steps"][0]["run"]
    assert 'gh workflow run rebuild.yml --ref "$BRANCH" -f maintain=true' in loop
    title = "Maintain the published index"
    assert title in loop
    assert f"'{title}'" in load(root / "rebuild.yml")["run-name"]
