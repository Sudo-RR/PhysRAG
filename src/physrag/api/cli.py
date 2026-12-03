"""The ``physrag`` command."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final, TextIO

from physrag import __version__
from physrag.operations.doctor import DoctorReport, run_checks
from physrag.registry.loader import RegistryInvalid, load_registry

REPORT_SCHEMA_VERSION: Final = 1
DEFAULT_REGISTRY: Final = Path("config/sources.yaml")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="physrag",
        description="Versioned retrieval for formalised mathematics and physics.",
    )
    parser.add_argument("--version", action="version", version=f"physrag {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    doctor = commands.add_parser("doctor", help="check that this machine can run PhysRAG")
    doctor.add_argument("--json", action="store_true", help="print a machine-readable report")

    sources = commands.add_parser("sources", help="work with the source registry")
    source_commands = sources.add_subparsers(
        dest="sources_command", required=True, metavar="SUBCOMMAND"
    )
    validate = source_commands.add_parser(
        "validate", help="check the registry against its schema and safety rules"
    )
    validate.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_REGISTRY,
        help="registry file (default: %(default)s)",
    )
    validate.add_argument("--json", action="store_true", help="print a machine-readable report")
    return parser


def _write_json(document: object, out: TextIO) -> None:
    out.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def render_doctor(report: DoctorReport, *, as_json: bool, out: TextIO) -> int:
    """Write the report and return the process exit code: 0 if every check passed."""
    if as_json:
        _write_json(report.to_json(), out)
    else:
        name_width = max((len(check.name) for check in report.checks), default=0)
        for check in report.checks:
            out.write(f"{check.status:<4}  {check.name:<{name_width}}  {check.detail}\n")
        failed = len(report.failures)
        out.write("All checks passed.\n" if failed == 0 else f"{failed} check(s) failed.\n")
    return 0 if report.ok else 1


def validate_sources(config: Path, *, as_json: bool, out: TextIO) -> int:
    """Load the registry, report every problem, and return 0 only if it is valid."""
    shown = config.as_posix()
    try:
        registry = load_registry(config)
    except RegistryInvalid as invalid:
        if as_json:
            _write_json(
                {
                    "schema_version": REPORT_SCHEMA_VERSION,
                    "config": shown,
                    "valid": False,
                    "sources": [],
                    "problems": [
                        {"location": problem.location, "message": problem.message}
                        for problem in invalid.problems
                    ],
                },
                out,
            )
        else:
            out.write(f"{shown}: invalid\n")
            for problem in invalid.problems:
                out.write(f"  {problem.location}: {problem.message}\n")
            out.write(f"{len(invalid.problems)} problem(s).\n")
        return 1

    sources = [{"id": source.id, "enabled": source.enabled} for source in registry.sources]
    if as_json:
        _write_json(
            {
                "schema_version": REPORT_SCHEMA_VERSION,
                "config": shown,
                "valid": True,
                "sources": sources,
                "problems": [],
            },
            out,
        )
    else:
        names = ", ".join(
            source.id if source.enabled else f"{source.id} (disabled)"
            for source in registry.sources
        )
        out.write(f"{shown}: valid, {len(sources)} source(s): {names}\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "doctor":
        return render_doctor(run_checks(), as_json=args.json, out=sys.stdout)
    if args.command == "sources" and args.sources_command == "validate":
        return validate_sources(args.config, as_json=args.json, out=sys.stdout)
    raise AssertionError(f"unhandled command: {args.command}")  # pragma: no cover
