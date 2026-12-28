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


def test_every_shard_together_runs_each_task_once(trial: Any) -> None:
    lines = (ROOT / "experiments/free-agent/fresh.tsv").read_text("utf8").splitlines()[1:]
    names = [line.split("\t")[0] for line in lines]
    assert len(names) == len(set(names)) == 89
    used = ("experiments/frontier-search/queries.tsv", "experiments/free-agent/tasks.tsv")
    for file in used:  # none was in an earlier test
        assert not set(names) & {
            line.split("\t")[0] for line in (ROOT / file).read_text("utf8").splitlines()
        }
    tops = ["Mathlib"] * 29 + ["Physlib"] * 30 + ["PhyslibFrontier"] * 30
    places = {name: (f"{top}/A/B.lean", 1) for name, top in zip(names, tops, strict=True)}
    tasks = trial.choose(places)
    ids = [task.id for task in tasks]
    workflow = (ROOT / ".github/workflows/free-agent.yml").read_text("utf8")
    listed = re.search(r"shard: \[([\d, ]+)\]", workflow)
    assert listed is not None
    shards = [int(shard) for shard in listed[1].split(",")]
    assert f'"$SHARD" {len(shards)} \\\n' in workflow
    assert sorted(t for s in shards for t in ids[s :: len(shards)]) == sorted(names)


@pytest.mark.skipif(sys.platform == "win32", reason="links to folders need a privilege there")
def test_the_search_is_the_writers_and_ranks_are_read_from_what_is_shown(
    trial: Any, sources: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (sources / "mathlib/Mathlib/B.lean").write_text("\ntheorem mirror : 1 = 1\n", "utf8")
    find = trial.Finder(sources.resolve(), tmp_path / "work")
    shown = find("mirror")
    assert shown == "mirror : theorem mirror : 1 = 1\n  Mathlib/B.lean:2"
    assert find.rank("mirror", shown) == 1
    assert find.rank("mirror", "Mathlib/A.lean:1:x\nMathlib/B.lean:2:theorem mirror : 1 = 1") == 2
    assert find.rank("mirror", "no matches") == 0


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
            | {"output": 0, "cached": 0, "problem": None}
            | {"calls": [[arm, {}, rank], [arm, {}, 0]]}
        )
        for task in ("a", "b")
        for arm, used, rank in (("grep", 100, 20), ("find", 50, 2))
    ]
    tasks = list(analyse.read([*lines, "noise", lines[0]])["m"].values())
    assert len(tasks) == 2
    text = analyse.compare(tasks, "find", "grep")
    assert "tokens saved 50.0% [50.0%, 50.0%]" in text
    assert "solved +100.0%" in text
    assert "grep 0.000 [0.000, 0.000]" in analyse.retrieval(tasks)
    assert "find 0.250 [0.250, 0.250]" in analyse.retrieval(tasks)
    assert analyse.repeats([task["find"] for task in tasks]) == 2


def test_every_download_is_pinned() -> None:
    text = (ROOT / ".github/workflows/free-agent.yml").read_text("utf8")
    models = re.findall(r"url: (https://huggingface\.co/\S+)\n\s+sha256: ([0-9a-f]{64})\n", text)
    assert len(models) == text.count("url: https://")
    assert all(re.search(r"/resolve/[0-9a-f]{40}/", url) for url, _ in models)
    assert re.search(r"SERVER_SHA256: [0-9a-f]{64}\n", text)
    assert text.count("| sha256sum -c") == 2


def test_the_short_answer_keeps_the_same_hits_in_order(trial: Any) -> None:
    def hit(name: str, origin: str | None) -> dict[str, Any]:
        place = {"path": "Mathlib/A.lean", "line": 3, "commit": "c" * 40}
        return {"name": name, "statement": f"theorem {name}", "additive_of": origin} | place

    groups = [{"hits": [hit("a", None)]}, {"hits": []}, {"hits": [hit("b", "c")]}]
    full = json.dumps({"schema_version": 1, "groups": groups}, separators=(",", ":"))
    brief = trial.short(full)
    assert brief == (
        "a : theorem a\n  Mathlib/A.lean:3\nb : theorem b (from c)\n  Mathlib/A.lean:3"
    )
    finder = trial.Finder.__new__(trial.Finder)
    finder.places = {"b": ("Mathlib/A.lean", 3), "z": ("Mathlib/Z.lean", 1)}
    assert [finder.rank("b", full), finder.rank("b", brief)] == [2, 2]
    assert [finder.rank("z", full), finder.rank("z", brief)] == [0, 0]
    assert trial.short('{"groups":[]}') == "no matches"
