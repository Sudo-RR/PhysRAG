"""The ``physrag`` command."""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

from physrag import __version__
from physrag.operations.doctor import DoctorReport, run_checks
from physrag.policy.base import TagPolicy
from physrag.registry.checks import Problem
from physrag.registry.loader import RegistryInvalid, load_registry
from physrag.resolve.git import RemoteCache
from physrag.resolve.ledger import LedgerCorrupt, TagLedger
from physrag.resolve.resolver import ResolutionReport, ResolvedSource, Resolver, Status

REPORT_SCHEMA_VERSION: Final = 1
DEFAULT_REGISTRY: Final = Path("config/sources.yaml")
DEFAULT_CACHE: Final = Path(".cache/physrag")
LEDGER_FILE: Final = "tag-ledger.json"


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
    resolve = source_commands.add_parser(
        "resolve",
        help="pin commits, toolchain and locked dependencies; runs no repository code",
    )
    for command in (validate, resolve):
        command.add_argument(
            "--config",
            type=Path,
            default=DEFAULT_REGISTRY,
            help="registry file (default: %(default)s)",
        )
        command.add_argument("--json", action="store_true", help="print a machine-readable report")
    resolve.add_argument(
        "--source",
        action="append",
        metavar="ID",
        help="resolve only this source (repeatable; default: every source)",
    )
    resolve.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE,
        help="where fetched Git objects and the tag ledger are kept (default: %(default)s)",
    )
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


def _report_invalid(shown: str, problems: Sequence[Problem], *, as_json: bool, out: TextIO) -> int:
    if as_json:
        _write_json(
            {
                "schema_version": REPORT_SCHEMA_VERSION,
                "config": shown,
                "valid": False,
                "sources": [],
                "problems": [
                    {"location": problem.location, "message": problem.message}
                    for problem in problems
                ],
            },
            out,
        )
    else:
        out.write(f"{shown}: invalid\n")
        for problem in problems:
            out.write(f"  {problem.location}: {problem.message}\n")
        out.write(f"{len(problems)} problem(s).\n")
    return 1


def validate_sources(config: Path, *, as_json: bool, out: TextIO) -> int:
    """Load the registry, report every problem, and return 0 only if it is valid."""
    shown = config.as_posix()
    try:
        registry = load_registry(config)
    except RegistryInvalid as invalid:
        return _report_invalid(shown, invalid.problems, as_json=as_json, out=out)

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


def _render_source(source: ResolvedSource, out: TextIO) -> None:
    out.write(f"{source.id}: {source.status}\n")
    if source.discovery is not None:
        text_only = " (source text only)" if source.source_only else ""
        out.write(
            f"  discovery    {source.discovery.ref} -> {source.discovery.commit[:12]}{text_only}\n"
        )
    if source.policy is not None:
        checked = len(source.policy.candidates)
        eligible = sum(candidate.eligible for candidate in source.policy.candidates)
        name = source.policy.policy
        out.write(f"  policy       {name}: {checked} tag(s) checked, {eligible} eligible\n")
    if source.elaboration is not None:
        if source.elaboration == source.discovery:
            out.write("  builds       the discovery commit\n")
        else:
            out.write(
                f"  builds       {source.elaboration.ref} -> {source.elaboration.commit[:12]}\n"
            )
    elif source.status is Status.RESOLVED:
        out.write("  builds       nothing: source text only\n")
    environment = source.environment
    if environment is not None:
        out.write(f"  toolchain    {environment.toolchain or 'unknown'}\n")
        lake = environment.lake
        if lake is not None and lake.evaluated:
            libraries = ", ".join(lake.libraries)
            out.write(
                f"  lake         {lake.file}: package {lake.package}; libraries {libraries}\n"
            )
        elif lake is not None:
            out.write(f"  lake         {lake.file}: not evaluated, needs the sandbox (§9.1)\n")
        names = ", ".join(package.package.name for package in environment.packages)
        out.write(
            f"  packages     {len(environment.packages)} locked"
            + (f": {names}\n" if names else "\n")
        )
        if environment.environment_id is not None:
            out.write(f"  environment  {environment.environment_id}\n")
    for problem in source.problems:
        out.write(f"  problem      {problem.location}: {problem.message}\n")


def render_resolution(report: ResolutionReport, *, as_json: bool, out: TextIO) -> int:
    if as_json:
        _write_json(report.to_json(), out)
    else:
        for source in report.sources:
            _render_source(source, out)
        counts = dict.fromkeys(Status, 0)
        for source in report.sources:
            counts[source.status] += 1
        summary = f"{counts[Status.RESOLVED]} resolved, {counts[Status.QUARANTINED]} quarantined"
        if counts[Status.DISABLED]:
            summary += f", {counts[Status.DISABLED]} disabled"
        out.write(summary + ".\n")
    return 0 if report.ok else 1


def resolve_sources(
    config: Path,
    *,
    only: Collection[str] | None,
    cache_dir: Path,
    as_json: bool,
    out: TextIO,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
    policies: Mapping[str, TagPolicy] | None = None,
    now: datetime.datetime | None = None,
) -> int:
    """Resolve the registry's sources. ``protocols``, ``url_map`` and ``policies`` let tests
    point registry URLs at local repositories; the command line never sets them."""
    shown = config.as_posix()
    try:
        registry = load_registry(config)
    except RegistryInvalid as invalid:
        return _report_invalid(shown, invalid.problems, as_json=as_json, out=out)
    if only:
        unknown = sorted(set(only) - {source.id for source in registry.sources})
        if unknown:
            out.write(f"{shown}: no source with id {', '.join(unknown)}\n")
            return 2
    try:
        ledger = TagLedger(cache_dir / LEDGER_FILE)
    except LedgerCorrupt as error:
        out.write(f"{error}; delete it to start a new ledger\n")
        return 1
    cache = RemoteCache(cache_dir, protocols=protocols, url_map=dict(url_map or {}))
    resolver = Resolver(registry, cache, ledger)
    if policies is not None:
        resolver.policies = policies
    report = resolver.resolve(only, now=now)
    ledger.save()
    return render_resolution(report, as_json=as_json, out=out)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "doctor":
        return render_doctor(run_checks(), as_json=args.json, out=sys.stdout)
    if args.command == "sources" and args.sources_command == "validate":
        return validate_sources(args.config, as_json=args.json, out=sys.stdout)
    if args.command == "sources" and args.sources_command == "resolve":
        return resolve_sources(
            args.config,
            only=args.source,
            cache_dir=args.cache_dir,
            as_json=args.json,
            out=sys.stdout,
        )
    raise AssertionError(f"unhandled command: {args.command}")  # pragma: no cover
