from __future__ import annotations

import io
import json

import pytest

from physrag import __version__
from physrag.api.cli import main, render_doctor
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
