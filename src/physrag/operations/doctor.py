"""Environment checks behind ``physrag doctor``.

Each check takes what it inspects as arguments, so tests can describe any
environment; :func:`run_checks` inspects the real one.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

MIN_PYTHON: Final = (3, 12)
REPORT_SCHEMA_VERSION: Final = 1
_COMMAND_TIMEOUT_SECONDS: Final = 10


class Status(StrEnum):
    """Outcome of one check."""

    OK = "ok"
    FAIL = "fail"


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One named check and what it found."""

    name: str
    status: Status
    detail: str


@dataclass(frozen=True, slots=True)
class DoctorReport:
    """All checks from one ``physrag doctor`` run."""

    checks: tuple[CheckResult, ...]

    @property
    def ok(self) -> bool:
        return all(check.status is Status.OK for check in self.checks)

    @property
    def failures(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if check.status is Status.FAIL)

    def to_json(self) -> dict[str, object]:
        """Machine-readable form; field names are part of the CLI contract."""
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "ok": self.ok,
            "checks": [
                {"name": check.name, "status": str(check.status), "detail": check.detail}
                for check in self.checks
            ],
        }


def check_python(version: tuple[int, int, int]) -> CheckResult:
    """PhysRAG targets Python 3.12 or newer."""
    found = ".".join(str(part) for part in version)
    if version[:2] >= MIN_PYTHON:
        return CheckResult("python", Status.OK, f"Python {found}")
    required = ".".join(str(part) for part in MIN_PYTHON)
    return CheckResult(
        "python", Status.FAIL, f"Python {found} found; {required} or newer is required"
    )


def _version_output(command: list[str]) -> str:
    completed = subprocess.run(  # noqa: S603 - fixed argv on a resolved executable, no shell
        command,
        capture_output=True,
        text=True,
        timeout=_COMMAND_TIMEOUT_SECONDS,
        check=True,
    )
    return completed.stdout.strip()


def check_git(
    locate: Callable[[str], str | None] = shutil.which,
    run: Callable[[list[str]], str] = _version_output,
) -> CheckResult:
    """Git is needed to resolve source refs to immutable commits (D01)."""
    path = locate("git")
    if path is None:
        return CheckResult(
            "git", Status.FAIL, "git not found on PATH; it is needed to resolve source revisions"
        )
    try:
        output = run([path, "--version"])
    except (OSError, subprocess.SubprocessError) as error:
        return CheckResult("git", Status.FAIL, f"git at {path} did not run: {error}")
    return CheckResult("git", Status.OK, output or f"git at {path}")


def run_checks() -> DoctorReport:
    """Inspect this machine."""
    return DoctorReport(checks=(check_python(sys.version_info[:3]), check_git()))
