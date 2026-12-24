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
    assert not record.success
    assert model.problem == "too long"
    assert trial.summarise([record])["grep"]["usage"] == {"input": 100, "cached": 0, "output": 7}
    assert sent[1]["messages"][-1] == {"role": "tool", "tool_call_id": "1", "content": "saw a"}


def test_every_download_is_pinned() -> None:
    text = (ROOT / ".github/workflows/free-agent.yml").read_text("utf8")
    models = re.findall(r"url: (https://huggingface\.co/\S+)\n\s+sha256: ([0-9a-f]{64})\n", text)
    assert len(models) == text.count("url: https://")
    assert all(re.search(r"/resolve/[0-9a-f]{40}/", url) for url, _ in models)
    assert re.search(r"SERVER_SHA256: [0-9a-f]{64}\n", text)
    assert text.count("| sha256sum -c") == 2
