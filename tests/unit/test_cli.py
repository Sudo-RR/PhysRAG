from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag import __version__
from physrag.api.cli import main, render_doctor, validate_sources
from physrag.operations.doctor import CheckResult, DoctorReport, Status

PASSING = DoctorReport(
    checks=(
        CheckResult("python", Status.OK, "Python 3.12.8"),
        CheckResult("git", Status.OK, "git version 2.47.1"),
    )
)
FAILING = DoctorReport(
    checks=(
        CheckResult("python", Status.OK, "Python 3.12.8"),
        CheckResult("git", Status.FAIL, "git not found on PATH"),
    )
)


def test_version_flag_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"physrag {__version__}"


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2
    assert "COMMAND" in capsys.readouterr().err


def test_doctor_text_when_all_pass() -> None:
    out = io.StringIO()
    assert render_doctor(PASSING, as_json=False, out=out) == 0
    assert out.getvalue().splitlines() == [
        "ok    python  Python 3.12.8",
        "ok    git     git version 2.47.1",
        "All checks passed.",
    ]


def test_doctor_text_counts_failures_and_exits_nonzero() -> None:
    out = io.StringIO()
    assert render_doctor(FAILING, as_json=False, out=out) == 1
    lines = out.getvalue().splitlines()
    assert "fail  git     git not found on PATH" in lines
    assert lines[-1] == "1 check(s) failed."


def test_doctor_json_is_stable_and_parseable() -> None:
    first, second = io.StringIO(), io.StringIO()
    assert render_doctor(FAILING, as_json=True, out=first) == 1
    render_doctor(FAILING, as_json=True, out=second)
    assert first.getvalue() == second.getvalue()
    assert json.loads(first.getvalue()) == FAILING.to_json()


def test_doctor_on_this_machine(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["schema_version"] == 1
    assert [check["name"] for check in report["checks"]] == ["python", "git"]
    # Development and CI machines need git, so the real run passes.
    assert exit_code == 0
    assert report["ok"] is True


# physrag sources validate


def write_registry(tmp_path: Path, document: dict[str, Any]) -> Path:
    path = tmp_path / "sources.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_committed_registry_validates(committed_registry: Path) -> None:
    out = io.StringIO()
    assert validate_sources(committed_registry, as_json=False, out=out) == 0
    assert out.getvalue().endswith("valid, 3 source(s): physlib, mathlib, frontier\n")


def test_disabled_sources_are_marked(
    tmp_path: Path, document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["enabled"] = False
    out = io.StringIO()
    assert validate_sources(write_registry(tmp_path, document), as_json=False, out=out) == 0
    assert out.getvalue().endswith("valid, 1 source(s): example (disabled)\n")


def test_valid_registry_json(tmp_path: Path, document: dict[str, Any]) -> None:
    path = write_registry(tmp_path, document)
    out = io.StringIO()
    assert validate_sources(path, as_json=True, out=out) == 0
    assert json.loads(out.getvalue()) == {
        "schema_version": 1,
        "config": path.as_posix(),
        "valid": True,
        "sources": [{"id": "example", "enabled": True}],
        "problems": [],
    }


def test_invalid_registry_lists_every_problem(
    tmp_path: Path, document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["url"] = "https://token@gitlab.com/example/Example.git"
    path = write_registry(tmp_path, document)
    out = io.StringIO()
    assert validate_sources(path, as_json=False, out=out) == 1
    assert out.getvalue().splitlines() == [
        f"{path.as_posix()}: invalid",
        "  sources[0].url: embedded credentials are not allowed",
        "  sources[0].url: host 'gitlab.com' is not in allowed_hosts",
        "2 problem(s).",
    ]


def test_invalid_registry_json(tmp_path: Path) -> None:
    path = tmp_path / "absent.yaml"
    out = io.StringIO()
    assert validate_sources(path, as_json=True, out=out) == 1
    report = json.loads(out.getvalue())
    assert report["valid"] is False
    assert report["sources"] == []
    assert [problem["location"] for problem in report["problems"]] == ["(file)"]


def test_sources_validate_through_main(
    committed_registry: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["sources", "validate", "--config", str(committed_registry), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True


def test_main_writes_utf8_whatever_the_code_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redirected on Windows, both standard streams start in the ANSI code page, often
    cp1252, which cannot encode text such as ``𝔤₁`` or ``∑``."""
    absent = tmp_path / "𝔤₁" / "sources.yaml"
    out_bytes, err_bytes = io.BytesIO(), io.BytesIO()
    out = io.TextIOWrapper(out_bytes, encoding="cp1252")
    err = io.TextIOWrapper(err_bytes, encoding="cp1252", errors="backslashreplace")
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    assert main(["sources", "validate", "--config", str(absent), "--json"]) == 1
    out.flush()
    assert json.loads(out_bytes.getvalue().decode("utf-8"))["config"] == absent.as_posix()
    with pytest.raises(SystemExit):
        main(["sources", "∑"])
    err.flush()
    assert "invalid choice: '∑'" in err_bytes.getvalue().decode("utf-8")
    assert (out.errors, err.errors) == ("strict", "backslashreplace")


def test_main_leaves_a_stream_without_an_encoding_alone(
    committed_registry: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert main(["sources", "validate", "--config", str(committed_registry), "--json"]) == 0
    assert json.loads(out.getvalue())["valid"] is True


def test_sources_needs_a_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["sources"])
    assert exit_info.value.code == 2
    assert "SUBCOMMAND" in capsys.readouterr().err
