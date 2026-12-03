"""The ``physrag`` command."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import TextIO

from physrag import __version__
from physrag.operations.doctor import DoctorReport, run_checks


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="physrag",
        description="Versioned retrieval for formalised mathematics and physics.",
    )
    parser.add_argument("--version", action="version", version=f"physrag {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    doctor = commands.add_parser("doctor", help="check that this machine can run PhysRAG")
    doctor.add_argument("--json", action="store_true", help="print a machine-readable report")
    return parser


def render_doctor(report: DoctorReport, *, as_json: bool, out: TextIO) -> int:
    """Write the report and return the process exit code: 0 if every check passed."""
    if as_json:
        out.write(json.dumps(report.to_json(), indent=2, sort_keys=True) + "\n")
    else:
        name_width = max((len(check.name) for check in report.checks), default=0)
        for check in report.checks:
            out.write(f"{check.status:<4}  {check.name:<{name_width}}  {check.detail}\n")
        failed = len(report.failures)
        out.write("All checks passed.\n" if failed == 0 else f"{failed} check(s) failed.\n")
    return 0 if report.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "doctor":
        return render_doctor(run_checks(), as_json=args.json, out=sys.stdout)
    raise AssertionError(f"unhandled command: {args.command}")  # pragma: no cover
