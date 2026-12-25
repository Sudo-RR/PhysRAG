"""The free agent trial's tools stay inside the libraries, and its accounting keeps failures."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import urllib.error
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def trial(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(sys, "path", [*sys.path])
    before = set(sys.modules)
    spec = importlib.util.spec_from_file_location("trial", ROOT / "experiments/free-agent/trial.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # The harness's dataclasses look their module up here while it loads.
    spec.loader.exec_module(module)
    yield module
    for name in set(sys.modules) - before:
        if name in {"agent_harness", "common", "lexical"}:
            del sys.modules[name]


@pytest.fixture
def sources(tmp_path: Path) -> Path:
    for folder in ("mathlib/Mathlib", "physlib/Physlib", "frontier/PhyslibFrontier"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "mathlib/Mathlib/A.lean").write_text("theorem a : 1 = 1\n-- two\n", "utf8")
    (tmp_path / "mathlib/secret.lean").write_text("secret", "utf8")
    (tmp_path / "mathlib/Mathlib/notes.txt").write_text("secret", "utf8")
    return tmp_path


def test_read_stays_inside_the_libraries(trial: Any, sources: Path) -> None:
    assert trial.read(sources, "Mathlib/A.lean", 1, 1) == "theorem a : 1 = 1"
    for path in (
        "Mathlib/../secret.lean",
        "/etc/passwd",
        "../mathlib/secret.lean",
        "Mathlib/notes.txt",
        "mathlib/Mathlib/A.lean",
        "Mathlib",
    ):
        assert trial.read(sources, path, 1) == "error: not a library file"


def test_a_malformed_call_becomes_an_empty_one(trial: Any) -> None:
    assert trial.arguments('{"pattern": "x"}') == {"pattern": "x"}
    assert trial.arguments("{broken") == {}
    assert trial.arguments("[1]") == {}


def test_only_a_model_on_this_machine_is_called(trial: Any) -> None:
    with pytest.raises(ValueError, match="this machine"):
        trial.LocalModel("https://api.example.com")


def test_a_failed_request_keeps_the_tokens_spent(
    trial: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = {"id": "1", "function": {"name": "grep", "arguments": '{"pattern": "a"}'}}
    first = {
        "choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [call]}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 7},
    }
    replies: list[Any] = [first, urllib.error.HTTPError("", 400, "", {}, io.BytesIO(b"too long"))]  # type: ignore[arg-type]
    sent = []

    def urlopen(request: Any, timeout: float) -> Any:
        assert timeout > 0
        sent.append(json.loads(request.data))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(trial.urllib.request, "urlopen", urlopen)
    model = trial.LocalModel("http://127.0.0.1:8080")
    task = trial.Task("a", "find a", "mathlib", frozenset({"a"}), {"a": "Mathlib.A"})
    schema = trial.tool("grep", "search", {"pattern": "string"})
    record = trial.run_task(model, task, "grep", [(schema, lambda i: f"saw {i['pattern']}")])
    assert [sum(u.get(k, 0) for u in record.usage) for k in ("input", "output")] == [100, 7]
    assert not record.success
    assert model.problem == "too long"
    assert sent[1]["messages"][-1] == {"role": "tool", "tool_call_id": "1", "content": "saw a"}


def test_every_shard_together_runs_each_new_task_once(trial: Any) -> None:
    files = ("experiments/frontier-search/queries.tsv", "experiments/free-agent/tasks.tsv")
    names = [
        line.split("\t")[0]
        for file in files
        for line in (ROOT / file).read_text("utf8").splitlines()[1:]
    ]
    assert len(names) == len(set(names)) == 84
    # Both files list 14 targets of each library in turn.
    rows = [
        [trial.LIBRARIES[i // 14 % 3], name, "", 1, "", "", "", "M"] for i, name in enumerate(names)
    ]
    tasks = [task.id for task in trial.choose(rows)]
    assert set(names) - set(tasks) == {names[0], names[14], names[28]}
    workflow = (ROOT / ".github/workflows/free-agent.yml").read_text("utf8")
    listed = re.search(r"shard: \[([\d, ]+)\]", workflow)
    assert listed is not None
    shards = [int(shard) for shard in listed[1].split(",")]
    assert f'"$SHARD" {len(shards)}\n' in workflow
    assert sorted(t for s in shards for t in tasks[s :: len(shards)]) == sorted(tasks)


def test_the_analysis_pairs_tasks_and_counts_failures(trial: Any) -> None:
    del trial  # puts nothing on the path: the analysis stands alone
    spec = importlib.util.spec_from_file_location(
        "analyse", ROOT / "experiments/free-agent/analyse.py"
    )
    assert spec is not None
    assert spec.loader is not None
    analyse = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(analyse)
    lines = [
        "job\tstep\t2026-12-25T01:00:00Z "
        + json.dumps(
            {"task": task, "model": "m", "arm": arm, "success": arm != "grep", "input": used}
            | {"output": 0, "cached": 0, "calls": [], "problem": None}
        )
        for task in ("a", "b")
        for arm, used in (("grep", 100), ("text", 50), ("combined", 25))
    ]
    tasks = list(analyse.read([*lines, "noise", lines[0]])["m"].values())
    assert len(tasks) == 2
    text = analyse.compare(tasks, "text", "grep")
    assert "tokens saved 50.0% [50.0%, 50.0%]" in text
    assert "solved +100.0%" in text


def test_every_download_is_pinned() -> None:
    text = (ROOT / ".github/workflows/free-agent.yml").read_text("utf8")
    models = re.findall(r"url: (https://huggingface\.co/\S+)\n\s+sha256: ([0-9a-f]{64})\n", text)
    assert len(models) == text.count("url: https://")
    assert all(re.search(r"/resolve/[0-9a-f]{40}/", url) for url, _ in models)
    assert re.search(r"SERVER_SHA256: [0-9a-f]{64}\n", text)
    assert text.count("| sha256sum -c") == 2
