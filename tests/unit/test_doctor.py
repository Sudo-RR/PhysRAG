from __future__ import annotations

import subprocess

import pytest

from physrag.operations.doctor import (
    CheckResult,
    DoctorReport,
    Status,
    check_git,
    check_python,
    run_checks,
)


@pytest.mark.parametrize("version", [(3, 12, 0), (3, 12, 8), (3, 13, 1), (4, 0, 0)])
def test_python_at_or_above_minimum_passes(version: tuple[int, int, int]) -> None:
    result = check_python(version)
    assert result.status is Status.OK
    assert ".".join(str(part) for part in version) in result.detail


@pytest.mark.parametrize("version", [(3, 11, 9), (3, 8, 0), (2, 7, 18)])
def test_python_below_minimum_fails_and_names_requirement(
    version: tuple[int, int, int],
) -> None:
    result = check_python(version)
    assert result.status is Status.FAIL
    assert "3.12 or newer" in result.detail


def test_git_missing_fails() -> None:
    result = check_git(locate=lambda _name: None)
    assert result.status is Status.FAIL
    assert "not found" in result.detail


def test_git_reports_its_version() -> None:
    commands: list[list[str]] = []

    def run(command: list[str]) -> str:
        commands.append(command)
        return "git version 2.47.1"

    result = check_git(locate=lambda _name: "/usr/bin/git", run=run)
    assert result == CheckResult("git", Status.OK, "git version 2.47.1")
    assert commands == [["/usr/bin/git", "--version"]]


def test_git_with_empty_output_still_passes() -> None:
    result = check_git(locate=lambda _name: "/usr/bin/git", run=lambda _command: "")
    assert result.status is Status.OK
    assert "/usr/bin/git" in result.detail


@pytest.mark.parametrize(
    "error",
    [
        OSError("permission denied"),
        subprocess.TimeoutExpired(cmd=["git", "--version"], timeout=10),
        subprocess.CalledProcessError(returncode=128, cmd=["git", "--version"]),
    ],
)
def test_git_that_does_not_run_fails(error: Exception) -> None:
    def run(_command: list[str]) -> str:
        raise error

    result = check_git(locate=lambda _name: "/usr/bin/git", run=run)
    assert result.status is Status.FAIL
    assert "did not run" in result.detail


def test_report_fails_if_any_check_fails() -> None:
    passed = CheckResult("python", Status.OK, "Python 3.12.8")
    failed = CheckResult("git", Status.FAIL, "git not found")
    report = DoctorReport(checks=(passed, failed))
    assert not report.ok
    assert report.failures == (failed,)


def test_empty_report_is_ok() -> None:
    assert DoctorReport(checks=()).ok


def test_report_json_contract() -> None:
    report = DoctorReport(checks=(CheckResult("git", Status.FAIL, "git not found"),))
    assert report.to_json() == {
        "schema_version": 1,
        "ok": False,
        "checks": [{"name": "git", "status": "fail", "detail": "git not found"}],
    }


def test_real_environment_runs_python_and_git_checks() -> None:
    report = run_checks()
    assert [check.name for check in report.checks] == ["python", "git"]
    # The test suite itself runs on a supported interpreter.
    assert report.checks[0].status is Status.OK
