"""The ``physrag`` command."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import io
import ipaddress
import json
import re
import sys
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import IO, TYPE_CHECKING, Final, TextIO

from physrag import __version__
from physrag.benchmark.baseline_a import DEFAULT_K, BaselineError, run_baseline_a
from physrag.benchmark.labels import LabelsInvalid, load_labels
from physrag.benchmark.queries import QuerySetInvalid, load_query_set
from physrag.benchmark.rules import RulesInvalid, load_rules
from physrag.benchmark.tasks import (
    BuildableCommit,
    ExternalReuseSummary,
    TaskGenerationError,
    TaskManifest,
    buildable_commits,
    generate_tasks,
)
from physrag.dense.models import (
    DEFAULT_BATCH,
    DEFAULT_MAX_TOKENS,
    DESCRIPTIONS,
    LARGE_MODEL,
    LOOKUP_MODEL,
    MODELS,
    RERANK_MODEL,
    TREES,
    local_path,
    pinned,
)
from physrag.lookup.order import MAX_PER_LIBRARY, OrderInvalid, load_order
from physrag.operations.doctor import DoctorReport, run_checks
from physrag.policy import POLICIES
from physrag.policy.base import TagPolicy
from physrag.registry.checks import Problem
from physrag.registry.loader import RegistryInvalid, load_registry
from physrag.registry.models import Registry, Source
from physrag.resolve.git import GitError, RemoteCache
from physrag.resolve.ledger import LedgerCorrupt, TagLedger
from physrag.resolve.resolver import ResolutionReport, ResolvedSource, Resolver, Status

if TYPE_CHECKING:
    from physrag.lookup.service import LookupService

REPORT_SCHEMA_VERSION: Final = 1
DEFAULT_REGISTRY: Final = Path("config/sources.yaml")
DEFAULT_ORDER: Final = Path("config/lookup.yaml")
DEFAULT_CACHE: Final = Path(".cache/physrag")
DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8765
DEFAULT_RULES: Final = Path("benchmarks/rules/v1.yaml")
DEFAULT_LABELS: Final = Path("benchmarks/labels/external-reuse.yaml")
DEFAULT_KNOWN_ANSWERS: Final = Path("benchmarks/known-answers.yaml")
DEFAULT_QUERY_SETS: Final = Path("benchmarks/query-sets")
DEFAULT_INDEX_REPOSITORY: Final = "Sudo-RR/PhysRAG"
DEFAULT_INDEX_DATASET: Final = "RithwikR/physrag-index"
"""Where the scheduled rebuild publishes the lookup's index, as releases."""
LEDGER_FILE: Final = "tag-ledger.json"
HISTORY_CACHE: Final = "history"
SNAPSHOT_CACHE: Final = "snapshots"
_PIN: Final = re.compile(r"([a-z][a-z0-9_]{0,31})=([0-9a-f]{40})")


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

    benchmark = commands.add_parser("benchmark", help="benchmark groundwork (SPECIFICATION §10)")
    benchmark_commands = benchmark.add_subparsers(
        dest="benchmark_command", required=True, metavar="SUBCOMMAND"
    )
    tasks = benchmark_commands.add_parser(
        "tasks",
        help="list candidate historical tasks from Git history and draw them under the rules",
    )
    tasks.add_argument(
        "--rules", type=Path, default=DEFAULT_RULES, help="selection rules (default: %(default)s)"
    )
    tasks.add_argument(
        "--labels",
        type=Path,
        default=DEFAULT_LABELS,
        help="external reuse labels, read if the rules use them (default: %(default)s)",
    )
    baseline = benchmark_commands.add_parser(
        "baseline-a", help="run baseline A, grep and read, on pinned commits"
    )
    baseline.add_argument("--queries", type=Path, required=True, help="query set (YAML)")
    baseline.add_argument(
        "--source",
        action="append",
        metavar="ID",
        help="search only this source (repeatable; default: every enabled source)",
    )
    baseline.add_argument(
        "-k", type=int, default=DEFAULT_K, help="results per query (default: %(default)s)"
    )
    baseline.add_argument(
        "--expect",
        metavar="DIGEST",
        help="exit 1 unless the run reproduces this digest, from an earlier report",
    )
    for command in (tasks, baseline):
        command.add_argument("--out", type=Path, required=True, help="where to write the JSON")
        command.add_argument(
            "--at",
            action="append",
            default=[],
            metavar="ID=COMMIT",
            help="read this source at this full commit SHA instead of its tracked ref (repeatable)",
        )
        command.add_argument(
            "--config",
            type=Path,
            default=DEFAULT_REGISTRY,
            help="registry file (default: %(default)s)",
        )
        command.add_argument(
            "--cache-dir",
            type=Path,
            default=DEFAULT_CACHE,
            help="where fetched Git objects and the tag ledger are kept (default: %(default)s)",
        )
    _add_dense(commands)
    _add_lookup(commands)
    _add_mcp(commands)
    _add_serve(commands)
    _add_quality(commands)
    _add_quality_sets(commands)
    _add_quality_oracle(commands)
    _add_overlay(commands)
    _add_graph(commands)
    _add_context(commands)
    return parser


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"expected a positive whole number, not {value}")
    return number


def _port(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 65535:
        raise argparse.ArgumentTypeError(f"expected a port from 0 to 65535, not {value}")
    return number


def _per_library(value: str) -> int:
    number = _positive(value)
    if number > MAX_PER_LIBRARY:
        raise argparse.ArgumentTypeError(f"at most {MAX_PER_LIBRARY} hits per library")
    return number


def _add_lookup(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    lookup = commands.add_parser(
        "lookup",
        help="look a declaration up by its full name or in words, with hits grouped by "
        "library in the lookup order (needs the dense extra)",
    )
    lookup.add_argument("text", help="a declaration's full name, or words describing it")
    lookup.add_argument(
        "--index",
        type=Path,
        required=True,
        help="index directory from physrag dense index, or a store from physrag dense update",
    )
    lookup.add_argument(
        "--maths",
        "--math",
        dest="mathematics",
        action="store_true",
        help="a mathematics question: show the order's mathematics library (Mathlib) first",
    )
    lookup.add_argument(
        "-k",
        "--per-library",
        type=_per_library,
        metavar="N",
        help=f"hits per library, at most {MAX_PER_LIBRARY} (default: the order's)",
    )
    lookup.add_argument("--json", action="store_true", help="print a machine-readable answer")
    lookup.add_argument(
        "--order",
        type=Path,
        default=DEFAULT_ORDER,
        help="lookup order file (default: %(default)s)",
    )
    lookup.add_argument(
        "--config", type=Path, default=DEFAULT_REGISTRY, help="registry file (default: %(default)s)"
    )
    lookup.add_argument(
        "--verify", action="store_true", help="check the index files' digests before searching"
    )
    _add_rerank(lookup)
    lookup.add_argument(
        "--threads", type=_positive, help="CPU threads for the model (default: all)"
    )
    lookup.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE,
        help="where models are kept (default: %(default)s)",
    )


def _add_mcp(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    mcp = commands.add_parser(
        "mcp",
        help="serve the lookup to agents over MCP, on standard input and output "
        "(needs the dense extra)",
    )
    _add_service_options(mcp)
    mcp.add_argument(
        "--context-graph",
        type=Path,
        help="optional checked graph for evidence prerequisites only; requires --context; "
        "does not change lookup ranking",
    )
    mcp.add_argument(
        "--context",
        action="store_true",
        help="also offer the experimental context and lookup_context tools: evidence "
        "packets from an index built with evidence",
    )


def _add_serve(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    serve = commands.add_parser(
        "serve", help="serve the lookup to agents over HTTP (needs the dense extra)"
    )
    _add_service_options(serve)
    serve.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help="address to listen on (default: %(default)s, this machine only)",
    )
    serve.add_argument(
        "--port",
        type=_port,
        default=DEFAULT_PORT,
        help="port to listen on, or 0 for any free one (default: %(default)s)",
    )


def _add_quality(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    quality = commands.add_parser(
        "quality",
        help="measure the lookup against queries with known answers (needs the dense extra)",
    )
    _add_service_options(quality)
    quality.add_argument(
        "--queries",
        type=Path,
        default=DEFAULT_KNOWN_ANSWERS,
        help="known-answer file (default: %(default)s)",
    )
    quality.add_argument(
        "--json", action="store_true", help="print every query's result, held out or not"
    )
    quality.add_argument(
        "--overlay",
        type=Path,
        help="an overlay from physrag overlay: lift the Mathlib that Physlib uses a little "
        "(experimental)",
    )
    quality.add_argument(
        "--graph",
        type=Path,
        help="a graph from physrag graph build: lift what each query's best Mathlib hits "
        "are about (experimental)",
    )


def _add_rerank(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--rerank",
        action="store_true",
        help=f"reorder each library's best hits with the {RERANK_MODEL} reranker: slower, "
        "and needs the model fetched and an index that holds its texts",
    )
    group.add_argument(
        "--combined",
        action="store_true",
        help="join a keyword search to the search by meaning, then reorder more of each "
        "library's best hits than --rerank does: the best answers and the slowest; for Mathlib "
        f"it also needs {DESCRIPTIONS.id} fetched",
    )
    group.add_argument(
        "--plain",
        action="store_true",
        help="search by meaning only, the fastest, even where the ranked lookup is ready",
    )
    parser.add_argument(
        "--ranked",
        type=Path,
        metavar="DIR",
        help="choose and order each library's candidates from every search with the trees in "
        "DIR, as --combined does and more. With no option, the default: the trees of "
        f"{TREES.id}, once fetched, on an index that holds {MODELS[LARGE_MODEL].id}'s vectors",
    )


def _add_quality_sets(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    sets = commands.add_parser(
        "quality-sets",
        help="build known-answer files from Mathlib's theorem lists and Physlib's API maps "
        "(needs the dense extra)",
    )
    sets.add_argument(
        "--index",
        type=Path,
        required=True,
        help="a store from physrag dense update, whose live index is followed, or an index "
        "directory; its commits are read, and only the answers it holds are kept",
    )
    sets.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_QUERY_SETS,
        help="directory to write the files to (default: %(default)s)",
    )
    sets.add_argument(
        "--order", type=Path, default=DEFAULT_ORDER, help="lookup order file (default: %(default)s)"
    )
    sets.add_argument(
        "--config", type=Path, default=DEFAULT_REGISTRY, help="registry file (default: %(default)s)"
    )
    sets.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE,
        help="where fetched Git objects are kept (default: %(default)s)",
    )


def _add_quality_oracle(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    oracle = commands.add_parser(
        "quality-oracle",
        help="diagnose routing: rank each tuning query's answer within the branches of the "
        "hierarchy that hold it (needs the dense extra)",
    )
    oracle.add_argument(
        "--index",
        type=Path,
        required=True,
        help="a store from physrag dense update, whose live index is followed, or an index "
        "directory",
    )
    oracle.add_argument(
        "--queries",
        type=Path,
        action="append",
        help=f"known-answer file, repeatable (default: {DEFAULT_KNOWN_ANSWERS.as_posix()})",
    )
    oracle.add_argument(
        "--order", type=Path, default=DEFAULT_ORDER, help="lookup order file (default: %(default)s)"
    )
    oracle.add_argument(
        "--config", type=Path, default=DEFAULT_REGISTRY, help="registry file (default: %(default)s)"
    )
    oracle.add_argument(
        "--threads", type=_positive, help="CPU threads for the model (default: all)"
    )
    oracle.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE,
        help="where models and the Git objects of physrag quality-sets are kept "
        "(default: %(default)s)",
    )
    oracle.add_argument("--json", action="store_true", help="print every query's ranks")


def _add_overlay(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    overlay = commands.add_parser(
        "overlay",
        help="count the Mathlib declarations Physlib refers to, from Physlib City's native "
        "metadata, for physrag quality --overlay (experimental)",
    )
    overlay.add_argument(
        "--native",
        type=Path,
        required=True,
        help="a downloaded and extracted native-full-evidence artifact of Physlib City: "
        "native.jsonl, native.sha256 and provenance.json",
    )
    overlay.add_argument("--out", type=Path, required=True, help="the overlay file to write")
    overlay.add_argument(
        "--source",
        default="physlib",
        help="the registry source whose index commit must match (default: %(default)s)",
    )
    overlay.add_argument(
        "--library",
        default="mathlib",
        help="the lookup library whose rows the overlay lifts (default: %(default)s)",
    )


def _add_context(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    from physrag.lookup.context import (
        DEFAULT_BUDGET,
        DEFAULT_PREREQUISITES,
        MAX_BUDGET,
        MAX_PREREQUISITES,
    )

    context = commands.add_parser(
        "context",
        help="print evidence packets for declarations by exact name (experimental; needs an "
        "index built with evidence)",
    )
    context.add_argument("names", nargs="+", help="exact declaration names, at most 20")
    context.add_argument(
        "--index", type=Path, required=True, help="a store or index directory with evidence"
    )
    context.add_argument(
        "--graph", type=Path, help="a graph from physrag graph build, to add prerequisites"
    )
    context.add_argument("--library", help="only rows of this source, such as mathlib")
    context.add_argument(
        "--budget",
        type=_positive,
        default=DEFAULT_BUDGET,
        help=f"most UTF-8 bytes per packet, at most {MAX_BUDGET} (default: %(default)s); "
        "a signature is never shortened",
    )
    context.add_argument(
        "--prerequisites",
        type=int,
        default=DEFAULT_PREREQUISITES,
        help=f"most declarations the statement names to add, at most {MAX_PREREQUISITES} "
        "(default: %(default)s)",
    )


def context_command(args: argparse.Namespace, out: TextIO) -> int:
    """Run ``physrag context``: one JSON document with a packet per row of each name."""
    from physrag.dense.index import DenseIndex, DenseIndexError
    from physrag.dense.store import StoreError, live_index
    from physrag.graph.store import GraphError, load_graph
    from physrag.lookup.context import ContextEngine, ContextError

    if len(args.names) > 20:
        out.write("error: give at most 20 names\n")
        return 2
    try:
        index = DenseIndex(live_index(args.index))
        graph = None if args.graph is None else load_graph(args.graph)
        engine = ContextEngine(index, graph)
        packets = engine.packets(
            args.names,
            library=args.library,
            budget=args.budget,
            prerequisites=args.prerequisites,
        )
    except (DenseIndexError, StoreError, GraphError, ContextError) as error:
        out.write(f"error: {error}\n")
        return 1
    found = {str(packet["name"]) for packet in packets}
    document = {
        "index": index.manifest["digest"],
        "packets": packets,
        "unknown": [name for name in args.names if name not in found],
    }
    out.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return 0 if packets else 3


def _add_graph(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    graph = commands.add_parser(
        "graph",
        help="import Physlib City's declaration graphs into a compact, checked form (experimental)",
    )
    graph_commands = graph.add_subparsers(dest="graph_command", required=True)
    build = graph_commands.add_parser(
        "build", help="build a graph from a downloaded and extracted City graph bundle"
    )
    build.add_argument(
        "--bundle", type=Path, required=True, help="the bundle.json of an extracted City release"
    )
    build.add_argument(
        "--out", type=Path, required=True, help="the graph directory to write; must not exist"
    )
    build.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_REGISTRY,
        help="registry whose roots and exclusions apply (default: %(default)s)",
    )
    check = graph_commands.add_parser(
        "check", help="check a graph and, given an index, join its rows to the graph"
    )
    check.add_argument("--graph", type=Path, required=True, help="a graph directory")
    check.add_argument(
        "--index",
        type=Path,
        help="a store from physrag dense update, or an index directory, to join",
    )
    check.add_argument("--json", action="store_true", help="print the report as JSON")


def _add_service_options(parser: argparse.ArgumentParser) -> None:
    """Options of the commands that keep the lookup open: mcp, serve and quality."""
    parser.add_argument(
        "--index",
        type=Path,
        required=True,
        help="a store from physrag dense update, whose live index is followed, or an index "
        "directory",
    )
    parser.add_argument(
        "--order", type=Path, default=DEFAULT_ORDER, help="lookup order file (default: %(default)s)"
    )
    parser.add_argument(
        "--config", type=Path, default=DEFAULT_REGISTRY, help="registry file (default: %(default)s)"
    )
    parser.add_argument(
        "--verify", action="store_true", help="check each index's file digests when it is opened"
    )
    _add_rerank(parser)
    parser.add_argument(
        "--threads", type=_positive, help="CPU threads for the model (default: all)"
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE,
        help="where models are kept (default: %(default)s)",
    )


def _add_dense(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    dense = commands.add_parser(
        "dense",
        help="dense retrieval prototype: pinned embedding models (needs the dense extra)",
    )
    dense_commands = dense.add_subparsers(dest="dense_command", required=True, metavar="SUBCOMMAND")
    models = sorted(MODELS)
    fetch = dense_commands.add_parser(
        "fetch", help="download a pinned model's files and check their SHA-256"
    )
    fetch.add_argument(
        "--model",
        action="append",
        required=True,
        choices=sorted(pinned()),
        help=f"model (repeatable); {RERANK_MODEL} is the reranker of --rerank, "
        f"and --combined also needs {DESCRIPTIONS.id}",
    )
    index = dense_commands.add_parser(
        "index", help="embed every declaration under the sources' roots, at pinned commits"
    )
    index.add_argument("--model", required=True, choices=models)
    index.add_argument("--out", type=Path, required=True, help="index directory to create")
    update = dense_commands.add_parser(
        "update",
        help="keep a store's live index current: rebuild it if a source's tracked ref moved, "
        "embedding only new texts, and switch to it in one step",
    )
    update.add_argument(
        "--store", type=Path, required=True, help="store directory (created if missing)"
    )
    update.add_argument(
        "--model",
        default=LOOKUP_MODEL,
        choices=models,
        help="model (default: %(default)s, the lookup's)",
    )
    update.add_argument(
        "--order",
        type=Path,
        default=DEFAULT_ORDER,
        help="lookup order a new index must fit (default: %(default)s)",
    )
    update.add_argument(
        "--keep",
        type=_positive,
        default=2,
        help="indexes kept: 1 keeps only the live one, 2 also the previous (default: %(default)s)",
    )
    update.add_argument("--report", type=Path, help="also write the outcome as JSON here")
    update.add_argument(
        "--large",
        action="store_true",
        help="also keep the larger model's vectors of each text, after Mathlib's description, "
        "which the ranked lookup reads (needs both fetched; slow the first time)",
    )
    update.add_argument(
        "--large-seed",
        type=Path,
        help="a folder of .npz files of digests and vectors already made, copied, not embedded",
    )
    for command in (index, update):
        command.add_argument(
            "--source",
            action="append",
            metavar="ID",
            help="index only this source (repeatable; default: every enabled source)",
        )
        command.add_argument(
            "--at",
            action="append",
            default=[],
            metavar="ID=COMMIT",
            help="read this source at this full commit SHA instead of its tracked ref (repeatable)",
        )
        command.add_argument(
            "--config",
            type=Path,
            default=DEFAULT_REGISTRY,
            help="registry file (default: %(default)s)",
        )
        command.add_argument(
            "--max-tokens",
            type=_positive,
            default=DEFAULT_MAX_TOKENS,
            help="tokens kept per declaration (default: %(default)s)",
        )
        command.add_argument(
            "--batch-size",
            type=_positive,
            default=DEFAULT_BATCH,
            help="declarations per model call (default: %(default)s)",
        )
    download = dense_commands.add_parser(
        "download",
        help="make the newest index the scheduled rebuild published, on Hugging Face or as a "
        "GitHub release, the store's live index, checking every file's SHA-256",
    )
    download.add_argument(
        "--dataset",
        default=DEFAULT_INDEX_DATASET,
        metavar="OWNER/NAME",
        help="Hugging Face dataset read first; if the index isn't found there, GitHub releases "
        "are read; '' reads only GitHub releases (default: %(default)s)",
    )
    download.add_argument(
        "--revision",
        metavar="REV",
        help="the dataset's branch, tag or full commit SHA instead of main; no fallback",
    )
    download.add_argument(
        "--store", type=Path, required=True, help="store directory (created if missing)"
    )
    download.add_argument(
        "--repository",
        default=DEFAULT_INDEX_REPOSITORY,
        metavar="OWNER/NAME",
        help="GitHub repository whose releases to read (default: %(default)s)",
    )
    download.add_argument(
        "--release",
        metavar="TAG",
        help="this GitHub release instead of the newest, such as "
        "index-20261209T041700000000Z; skips Hugging Face",
    )
    download.add_argument(
        "--order",
        type=Path,
        default=DEFAULT_ORDER,
        help="lookup order the index must fit (default: %(default)s)",
    )
    download.add_argument(
        "--config", type=Path, default=DEFAULT_REGISTRY, help="registry file (default: %(default)s)"
    )
    download.add_argument(
        "--keep",
        type=_positive,
        default=2,
        help="indexes kept: 1 keeps only the live one, 2 also the previous (default: %(default)s)",
    )
    packaged = dense_commands.add_parser(
        "package",
        help="write a store's live index, its tag and its release notes to a new directory, "
        "for the scheduled rebuild to publish as a GitHub release",
    )
    packaged.add_argument("--store", type=Path, required=True, help="store directory")
    packaged.add_argument(
        "--out", type=Path, required=True, help="directory to write (must not exist)"
    )
    packaged.add_argument(
        "--order",
        type=Path,
        default=DEFAULT_ORDER,
        help="lookup order the index must fit (default: %(default)s)",
    )
    packaged.add_argument(
        "--config", type=Path, default=DEFAULT_REGISTRY, help="registry file (default: %(default)s)"
    )
    rollback = dense_commands.add_parser(
        "rollback", help="make a store's previous index live again"
    )
    rollback.add_argument("--store", type=Path, required=True, help="store directory")
    index.add_argument(
        "--sample",
        type=_positive,
        metavar="N",
        help="embed a seeded sample of at most N declarations from each source, to measure "
        "a model without embedding everything (default: all)",
    )
    search = dense_commands.add_parser("search", help="search an index for a text or a query set")
    search.add_argument(
        "--index", type=Path, required=True, help="index directory, or a store for its live index"
    )
    wanted = search.add_mutually_exclusive_group(required=True)
    wanted.add_argument("--text", help="search for this text and print the hits")
    wanted.add_argument("--queries", type=Path, help="run this query set (YAML); needs --out")
    search.add_argument("--out", type=Path, help="where to write the query set's report")
    search.add_argument(
        "--source", action="append", metavar="ID", help="with --text: only this source"
    )
    search.add_argument(
        "-k", type=_positive, default=DEFAULT_K, help="results per query (default: %(default)s)"
    )
    search.add_argument(
        "--verify", action="store_true", help="check the index files' digests before searching"
    )
    for command in (index, update, search):
        command.add_argument(
            "--threads", type=_positive, help="CPU threads for the model (default: all)"
        )
    for command in (fetch, index, update, search):
        command.add_argument(
            "--cache-dir",
            type=Path,
            default=DEFAULT_CACHE,
            help="where models and fetched Git objects are kept (default: %(default)s)",
        )


def _write_json(document: object, out: TextIO) -> None:
    out.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def _write_utf8(stream: TextIO) -> None:
    """Write the standard stream in UTF-8, keeping its error handler. Redirected to a file or a
    pipe on Windows, Python writes it in the ANSI code page, often cp1252, which cannot encode
    characters such as ``₁`` or ``∑`` in names. A stream that is not over bytes, such as a
    ``StringIO``, has no encoding to change."""
    if isinstance(stream, io.TextIOWrapper):
        stream.reconfigure(encoding="utf-8", errors=stream.errors)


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


def _report_problems(shown: str, problems: Sequence[Problem], out: TextIO) -> int:
    out.write(f"{shown}: invalid\n")
    for problem in problems:
        out.write(f"  {problem.location}: {problem.message}\n")
    out.write(f"{len(problems)} problem(s).\n")
    return 1


def _report_invalid(shown: str, problems: Sequence[Problem], *, as_json: bool, out: TextIO) -> int:
    if not as_json:
        return _report_problems(shown, problems, out)
    _write_json(
        {
            "schema_version": REPORT_SCHEMA_VERSION,
            "config": shown,
            "valid": False,
            "sources": [],
            "problems": [
                {"location": problem.location, "message": problem.message} for problem in problems
            ],
        },
        out,
    )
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


def _pins(values: Sequence[str], out: TextIO) -> dict[str, str] | None:
    pins: dict[str, str] = {}
    for value in values:
        match = _PIN.fullmatch(value)
        if match is None:
            out.write(f"--at {value!r}: expected ID=COMMIT, with a full 40-digit commit SHA\n")
            return None
        pins[match[1]] = match[2]
    return pins


def _write_report(document: object, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        _write_json(document, handle)


def _render_reuse(external: ExternalReuseSummary, out: TextIO) -> None:
    out.write(
        f"{external.category}: set-aside {', '.join(external.sources)} tasks labelled as "
        f"reusing {external.reference} (head {external.reference_head[:12]})\n"
    )
    for status in external.splits:
        out.write(
            f"  {status.split}: drew {status.drawn} of {status.wanted}; "
            f"{status.set_aside} set aside, {status.without_reference} without a reference, "
            f"{status.labelled} labelled, {status.relevant} relevant\n"
        )
        if status.next:
            out.write(
                f"    stopped at {status.next[0].task}, which needs a label "
                f"({len(status.next)} listed in the manifest)\n"
            )
    for task in external.unused_labels:
        out.write(f"  warning: no set-aside task with a reference is {task}; its label is unused\n")


def _render_tasks(manifest: TaskManifest, path: Path, out: TextIO) -> None:
    for source in manifest.sources:
        out.write(
            f"{source.id} ({source.category}): {source.commits} commit(s) in the splits, "
            f"head {source.head[:12]}\n"
        )
        eligible = ", ".join(f"{split} {count}" for split, count in source.eligible.items())
        out.write(f"  eligible   {eligible}\n")
        if any(source.set_aside.values()):
            set_aside = ", ".join(f"{split} {count}" for split, count in source.set_aside.items())
            out.write(f"  set aside  {set_aside}, for external reuse labelling\n")
        excluded = ", ".join(
            f"{reason} {count}" for reason, count in source.excluded.items() if count
        )
        out.write(f"  excluded   {excluded or 'none'}\n")
        if source.buildable_parents is not None:
            out.write(f"  buildable  {len(source.buildable_parents)} commit(s) may be built\n")
    if manifest.external_reuse is not None:
        _render_reuse(manifest.external_reuse, out)
    status = manifest.rules_status
    use = "may be used for evaluation" if status == "frozen" else "a draft, not for evaluation"
    out.write(
        f"Wrote {len(manifest.tasks)} task(s) to {path.as_posix()} "
        f"(rules v{manifest.rules_version}, {status}: {use}).\n"
    )


def benchmark_tasks(
    config: Path,
    rules_path: Path,
    out_path: Path,
    *,
    at: Sequence[str],
    cache_dir: Path,
    out: TextIO,
    labels_path: Path = DEFAULT_LABELS,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
    policies: Mapping[str, TagPolicy] | None = None,
) -> int:
    """List and draw candidate tasks. The labels are read only when the rules have an
    external_reuse section. ``protocols``, ``url_map`` and ``policies`` let tests point
    registry URLs at local repositories; the command line never sets them."""
    try:
        registry = load_registry(config)
    except RegistryInvalid as invalid:
        return _report_problems(config.as_posix(), invalid.problems, out)
    try:
        rules = load_rules(rules_path)
    except RulesInvalid as invalid:
        return _report_problems(rules_path.as_posix(), invalid.problems, out)
    reuse = rules.tasks.external_reuse
    labels = None
    if reuse is not None:
        try:
            labels = load_labels(labels_path)
        except LabelsInvalid as invalid:
            return _report_problems(labels_path.as_posix(), invalid.problems, out)
    pins = _pins(at, out)
    if pins is None:
        return 2
    try:
        ledger = TagLedger(cache_dir / LEDGER_FILE)
    except LedgerCorrupt as error:
        out.write(f"{error}; delete it to start a new ledger\n")
        return 1
    url_map = dict(url_map or {})
    cache = RemoteCache(cache_dir, protocols=protocols, url_map=url_map)
    history = RemoteCache(cache_dir / HISTORY_CACHE, protocols=protocols, url_map=url_map)
    try:
        used = set(rules.tasks.categories) | ({reuse.reference} if reuse else set())
        buildable: dict[str, tuple[BuildableCommit, ...]] = {}
        for source in registry.sources:
            if source.id in used and source.enabled:
                commits = buildable_commits(
                    source, cache, ledger, POLICIES if policies is None else policies
                )
                if commits is not None:
                    buildable[source.id] = commits
        manifest = generate_tasks(
            rules, registry, history, heads=pins, buildable=buildable, labels=labels
        )
    except (GitError, TaskGenerationError) as error:
        out.write(f"error: {error}\n")
        return 1
    ledger.save()
    _write_report(manifest.to_json(), out_path)
    _render_tasks(manifest, out_path, out)
    return 0


def benchmark_baseline_a(
    config: Path,
    queries_path: Path,
    out_path: Path,
    *,
    only: Collection[str] | None,
    at: Sequence[str],
    k: int,
    expect: str | None,
    cache_dir: Path,
    out: TextIO,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Run baseline A and write its report. ``protocols`` and ``url_map`` are for tests."""
    try:
        registry = load_registry(config)
    except RegistryInvalid as invalid:
        return _report_problems(config.as_posix(), invalid.problems, out)
    try:
        query_set = load_query_set(queries_path)
    except QuerySetInvalid as invalid:
        return _report_problems(queries_path.as_posix(), invalid.problems, out)
    pins = _pins(at, out)
    if pins is None:
        return 2
    enabled = [source for source in registry.sources if source.enabled]
    unknown = sorted(set(only or ()) - {source.id for source in enabled})
    if unknown:
        out.write(f"--source {', '.join(unknown)}: no enabled source has that ID\n")
        return 2
    named = {source_id for query in query_set.queries for source_id in query.sources or ()}
    strangers = sorted(named - {source.id for source in registry.sources})
    if strangers:
        out.write(
            f"{queries_path.as_posix()}: queries name sources the registry lacks: "
            f"{', '.join(strangers)}\n"
        )
        return 1
    cache = RemoteCache(
        cache_dir / SNAPSHOT_CACHE, protocols=protocols, url_map=dict(url_map or {}), partial=False
    )
    sources = [source for source in enabled if not only or source.id in only]
    try:
        report = run_baseline_a(query_set, sources, cache, commits=pins, k=k)
    except (GitError, BaselineError) as error:
        out.write(f"error: {error}\n")
        return 1
    _write_report(report, out_path)
    corpora = report["corpus"]
    assert isinstance(corpora, list)  # noqa: S101 - built by run_baseline_a
    for corpus in corpora:
        out.write(
            f"{corpus['source']}: {corpus['commit'][:12]}, {corpus['files']} file(s), "
            f"{corpus['bytes']} bytes, {corpus['declarations']} declaration(s), "
            f"{len(corpus['skipped'])} skipped\n"
        )
    out.write(
        f"Ran {len(query_set.queries)} {query_set.purpose} query(s); wrote "
        f"{out_path.as_posix()}.\ndigest {report['digest']}\n"
    )
    if expect is not None and expect != report["digest"]:
        out.write(f"The run does not reproduce the expected digest {expect}.\n")
        return 1
    return 0


def _index_inputs(
    args: argparse.Namespace, out: TextIO
) -> tuple[Registry, list[Source], dict[str, str]] | int:
    """The registry, the enabled sources chosen with ``--source``, and the ``--at`` pins,
    or an exit code after reporting what is wrong."""
    try:
        registry = load_registry(args.config)
    except RegistryInvalid as invalid:
        return _report_problems(args.config.as_posix(), invalid.problems, out)
    pins = _pins(args.at, out)
    if pins is None:
        return 2
    enabled = [source for source in registry.sources if source.enabled]
    unknown = sorted(set(args.source or ()) - {source.id for source in enabled})
    if unknown:
        out.write(f"--source {', '.join(unknown)}: no enabled source has that ID\n")
        return 2
    chosen = [source for source in enabled if not args.source or source.id in args.source]
    return registry, chosen, pins


def dense_command(
    args: argparse.Namespace,
    out: TextIO,
    *,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Run a ``physrag dense`` subcommand. ``protocols`` and ``url_map`` are for tests."""
    try:
        from physrag.dense import commands as dense  # needs the dense extra
    except ImportError as error:
        out.write(
            f"physrag dense needs the dense extra; {error.name} is missing. "
            "Install it with: uv sync --extra dense\n"
        )
        return 2
    if args.dense_command == "fetch":
        return dense.fetch_models(args.model, cache_dir=args.cache_dir, out=out)
    if args.dense_command == "rollback":
        return dense.roll_back(args.store, out=out)
    if args.dense_command in {"download", "package"}:
        try:
            registry = load_registry(args.config)
            order = load_order(args.order, registry)
        except RegistryInvalid as invalid:
            return _report_problems(args.config.as_posix(), invalid.problems, out)
        except OrderInvalid as invalid:
            return _report_problems(args.order.as_posix(), invalid.problems, out)
        if args.dense_command == "package":
            return dense.package_store(
                args.store, args.out, order=order, registered=registry.sources, out=out
            )
        return dense.download_store(
            args.store,
            repository=args.repository,
            release=args.release,
            order=order,
            registered=registry.sources,
            keep=args.keep,
            out=out,
            dataset=args.dataset,
            revision=args.revision,
        )
    if args.dense_command in {"index", "update"}:
        inputs = _index_inputs(args, out)
        if isinstance(inputs, int):
            return inputs
        registry, chosen, pins = inputs
        if args.dense_command == "index":
            return dense.build_index(
                args.model,
                chosen,
                args.out,
                pins=pins,
                max_tokens=args.max_tokens,
                batch_size=args.batch_size,
                threads=args.threads,
                cache_dir=args.cache_dir,
                out=out,
                sample=args.sample,
                protocols=protocols,
                url_map=url_map,
            )
        try:
            order = load_order(args.order, registry)
        except OrderInvalid as invalid:
            return _report_problems(args.order.as_posix(), invalid.problems, out)
        return dense.update_store(
            args.model,
            chosen,
            args.store,
            order=order,
            registered=registry.sources,
            pins=pins,
            keep=args.keep,
            max_tokens=args.max_tokens,
            batch_size=args.batch_size,
            threads=args.threads,
            cache_dir=args.cache_dir,
            report=args.report,
            out=out,
            protocols=protocols,
            url_map=url_map,
            large=args.large,
            large_seed=args.large_seed,
        )
    if args.text is not None:
        if args.out is not None:
            out.write("--out goes with --queries; --text prints its hits\n")
            return 2
        return dense.search_text(
            args.index,
            args.text,
            k=args.k,
            sources=args.source,
            verify=args.verify,
            threads=args.threads,
            cache_dir=args.cache_dir,
            out=out,
        )
    if args.out is None or args.source is not None:
        out.write("--queries needs --out, and takes its sources from each query\n")
        return 2
    try:
        query_set = load_query_set(args.queries)
    except QuerySetInvalid as invalid:
        return _report_problems(args.queries.as_posix(), invalid.problems, out)
    return dense.run_queries(
        args.index,
        query_set,
        args.out,
        k=args.k,
        verify=args.verify,
        threads=args.threads,
        cache_dir=args.cache_dir,
        out=out,
    )


def _default_ranked(args: argparse.Namespace, err: TextIO) -> None:
    """With no search chosen, choose the ranked lookup (ADR 0007) if its trees are fetched
    and the live index holds the larger model's vectors; otherwise leave the plain search."""
    if args.rerank or args.combined or args.plain or args.ranked is not None:
        return
    from physrag.dense.commands import MODELS_CACHE
    from physrag.dense.store import StoreError, live_index

    models = args.cache_dir / MODELS_CACHE
    if not all(local_path(models, TREES, file).is_file() for file in TREES.files):
        return
    try:
        manifest = json.loads((live_index(args.index) / "manifest.json").read_text("utf-8"))
        held = "large-vectors.npy" in manifest["files"]
    except (OSError, ValueError, KeyError, TypeError, StoreError):
        held = False
    if held:
        args.ranked = models / TREES.id
    else:
        err.write(
            f"note: {TREES.id} is fetched, but the index holds no {MODELS[LARGE_MODEL].id} "
            "vectors, so this is the plain search; physrag dense download fetches a newer index\n"
        )


def lookup_command(args: argparse.Namespace, out: TextIO) -> int:
    """Run ``physrag lookup``."""
    try:
        from physrag.lookup import commands as lookup  # needs the dense extra
    except ImportError as error:
        out.write(
            f"physrag lookup needs the dense extra; {error.name} is missing. "
            "Install it with: uv sync --extra dense\n"
        )
        return 2
    try:
        registry = load_registry(args.config)
    except RegistryInvalid as invalid:
        return _report_problems(args.config.as_posix(), invalid.problems, out)
    try:
        order = load_order(args.order, registry)
    except OrderInvalid as invalid:
        return _report_problems(args.order.as_posix(), invalid.problems, out)
    _default_ranked(args, sys.stderr)
    return lookup.run_lookup(
        args.index,
        args.text,
        order=order,
        sources=registry.sources,
        mathematics=args.mathematics,
        per_library=args.per_library,
        verify=args.verify,
        threads=args.threads,
        cache_dir=args.cache_dir,
        as_json=args.json,
        out=out,
        rerank=args.rerank,
        combined=args.combined,
        ranked=args.ranked,
    )


def _start_service(args: argparse.Namespace, err: TextIO, command: str) -> LookupService | int:
    """Open the lookup for a command that keeps it open, or report why it cannot open, on
    ``err``, and return the command's exit status."""
    try:
        from physrag.lookup.overlay import load_overlay
        from physrag.lookup.service import UNAVAILABLE, LookupService  # needs the dense extra
    except ImportError as error:
        err.write(
            f"physrag {command} needs the dense extra; {error.name} is missing. "
            "Install it with: uv sync --extra dense\n"
        )
        return 2
    try:
        registry = load_registry(args.config)
    except RegistryInvalid as invalid:
        return _report_problems(args.config.as_posix(), invalid.problems, err)
    try:
        order = load_order(args.order, registry)
    except OrderInvalid as invalid:
        return _report_problems(args.order.as_posix(), invalid.problems, err)
    _default_ranked(args, err)
    try:
        # Only physrag quality takes an overlay or a graph.
        overlay_path: Path | None = getattr(args, "overlay", None)
        graph_path: Path | None = getattr(args, "graph", None)
        graph = None
        if graph_path is not None:
            from physrag.graph.store import GraphError, load_graph

            try:
                graph = load_graph(graph_path)
            except GraphError as error:
                err.write(f"error: {error}\n")
                return 1
        return LookupService(
            args.index,
            order,
            registry.sources,
            verify=args.verify,
            threads=args.threads,
            cache_dir=args.cache_dir,
            rerank=args.rerank,
            combined=args.combined,
            ranked=args.ranked,
            overlay=None if overlay_path is None else load_overlay(overlay_path),
            graph=graph,
        )
    except UNAVAILABLE as error:
        err.write(f"error: {error}\n")
        return 1


def mcp_command(
    args: argparse.Namespace, err: TextIO, *, reader: IO[bytes], writer: IO[bytes]
) -> int:
    """Run ``physrag mcp``: serve the lookup on ``reader`` and ``writer`` until the client
    closes its end. Problems go to ``err``, since ``writer`` carries only messages."""
    service = _start_service(args, err, "mcp")
    if isinstance(service, int):
        return service
    from physrag.mcp.lookup import lookup_tool
    from physrag.mcp.protocol import Server

    tools = [lookup_tool(service)]
    if args.context_graph is not None and not args.context:
        err.write("error: --context-graph requires --context\n")
        return 2
    if args.context:
        from physrag.graph.store import GraphError, load_graph
        from physrag.mcp.context import context_tools

        try:
            graph = None if args.context_graph is None else load_graph(args.context_graph)
        except GraphError as error:
            err.write(f"error: {error}\n")
            return 1
        tools.extend(context_tools(service, graph))
    Server(tools, name="physrag", version=__version__).serve(reader, writer)
    return 0


def _loopback(host: str) -> bool:
    """Whether ``host`` names this machine only."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def serve_command(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``physrag serve``: answer lookups over HTTP until interrupted."""
    service = _start_service(args, err, "serve")
    if isinstance(service, int):
        return service
    from physrag.web.server import LookupServer

    try:
        server = LookupServer((args.host, args.port), service)
    except OSError as error:
        err.write(f"error: cannot listen on {args.host} port {args.port}: {error}\n")
        return 1
    if not _loopback(args.host):
        err.write(
            f"warning: {args.host} can be reached from other machines, and physrag serve "
            "has no sign-in or rate limits\n"
        )
    url = f"http://{args.host}:{server.server_port}"
    out.write(f"Serving the lookup: POST {url}/lookup, GET {url}/health. Stop with Ctrl+C.\n")
    out.flush()
    with server, contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0


def quality_command(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``physrag quality``: every known-answer query, then the totals."""
    service = _start_service(args, err, "quality")
    if isinstance(service, int):
        return service
    from physrag.lookup import quality
    from physrag.lookup.service import UNAVAILABLE

    try:
        known = quality.load_known_answers(args.queries, service.order)
    except quality.KnownAnswersInvalid as invalid:
        return _report_problems(args.queries.as_posix(), invalid.problems, err)
    off = {library.id for library in service.order.off}
    if skipped := sum(query.library in off for query in known):
        err.write(
            f"note: left out {skipped} queries for libraries switched off in the lookup order\n"
        )
        known = tuple(query for query in known if query.library not in off)
    try:
        results = quality.measure(
            known,
            lambda text, maths, depth: service.answer(text, mathematics=maths, per_library=depth),
        )
        reranker = None if service.reranker is None else service.reranker.model.id
        report = quality.report_json(
            results,
            service.status(),
            reranker,
            service.overlay_status(),
            service.graph_status(),
        )
    except UNAVAILABLE as error:
        err.write(f"error: {error}\n")
        return 1
    if args.json:
        _write_json(report, out)
    else:
        quality.render(report, known, out)
    return 0


def quality_sets_command(
    args: argparse.Namespace,
    out: TextIO,
    *,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Run ``physrag quality-sets``. ``protocols`` and ``url_map`` are for tests."""
    try:
        from physrag.lookup import sets  # needs the dense extra
    except ImportError as error:
        out.write(
            f"physrag quality-sets needs the dense extra; {error.name} is missing. "
            "Install it with: uv sync --extra dense\n"
        )
        return 2
    try:
        registry = load_registry(args.config)
    except RegistryInvalid as invalid:
        return _report_problems(args.config.as_posix(), invalid.problems, out)
    try:
        order = load_order(args.order, registry)
    except OrderInvalid as invalid:
        return _report_problems(args.order.as_posix(), invalid.problems, out)
    return sets.build_query_sets(
        args.index,
        args.out,
        order=order,
        sources=registry.sources,
        cache_dir=args.cache_dir,
        out=out,
        protocols=protocols,
        url_map=url_map,
    )


def quality_oracle_command(
    args: argparse.Namespace,
    out: TextIO,
    err: TextIO,
    *,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Run ``physrag quality-oracle``. ``protocols`` and ``url_map`` are for tests."""
    try:
        from physrag.lookup.oracle import run_oracle  # needs the dense extra
    except ImportError as error:
        err.write(
            f"physrag quality-oracle needs the dense extra; {error.name} is missing. "
            "Install it with: uv sync --extra dense\n"
        )
        return 2
    try:
        registry = load_registry(args.config)
    except RegistryInvalid as invalid:
        return _report_problems(args.config.as_posix(), invalid.problems, err)
    try:
        order = load_order(args.order, registry)
    except OrderInvalid as invalid:
        return _report_problems(args.order.as_posix(), invalid.problems, err)
    from physrag.lookup import quality

    queries = []
    for path in args.queries or [DEFAULT_KNOWN_ANSWERS]:
        try:
            known = quality.load_known_answers(path, order)
        except quality.KnownAnswersInvalid as invalid:
            return _report_problems(path.as_posix(), invalid.problems, err)
        queries += [(path.as_posix(), query) for query in known]
    return run_oracle(
        args.index,
        queries,
        order=order,
        sources=registry.sources,
        threads=args.threads,
        cache_dir=args.cache_dir,
        as_json=args.json,
        out=out,
        err=err,
        protocols=protocols,
        url_map=url_map,
    )


def overlay_command(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    """Run ``physrag overlay``: read Physlib City's native metadata and write the overlay."""
    from physrag.lookup.overlay import ROOTS, OverlayError, read_native, save_overlay

    try:
        overlay = read_native(args.native, source=args.source, library=args.library)
        save_overlay(overlay, args.out)
    except OverlayError as error:
        err.write(f"error: {error}\n")
        return 1
    out.write(
        f"{len(overlay.declarations):,} Mathlib declarations referred to by Physlib "
        f"{overlay.physlib[:12]}, built against Mathlib {overlay.mathlib[:12]}:\n"
    )
    for root in ROOTS:
        count = sum(1 for uses in overlay.declarations.values() if root in uses.counts)
        out.write(f"  {root}: {count:,}\n")
    out.write(f"Wrote {args.out.as_posix()}.\n")
    return 0


def graph_command(args: argparse.Namespace, out: TextIO) -> int:
    """Run ``physrag graph build`` or ``physrag graph check``."""
    from physrag.graph.commands import run_build, run_check

    if args.graph_command == "build":
        try:
            registry = load_registry(args.config)
        except RegistryInvalid as error:
            return _report_problems(args.config.as_posix(), error.problems, out)
        return run_build(args.bundle, args.out, registry.sources, out)
    return run_check(args.graph, args.index, args.json, out)


def main(argv: Sequence[str] | None = None) -> int:
    # Before anything is written. physrag mcp writes its replies to the bytes beneath standard
    # output, which this leaves alone.
    _write_utf8(sys.stdout)
    _write_utf8(sys.stderr)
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
    if args.command == "benchmark" and args.benchmark_command == "tasks":
        return benchmark_tasks(
            args.config,
            args.rules,
            args.out,
            at=args.at,
            cache_dir=args.cache_dir,
            out=sys.stdout,
            labels_path=args.labels,
        )
    if args.command == "benchmark" and args.benchmark_command == "baseline-a":
        return benchmark_baseline_a(
            args.config,
            args.queries,
            args.out,
            only=args.source,
            at=args.at,
            k=args.k,
            expect=args.expect,
            cache_dir=args.cache_dir,
            out=sys.stdout,
        )
    if args.command == "dense":
        return dense_command(args, sys.stdout)
    if args.command == "lookup":
        return lookup_command(args, sys.stdout)
    if args.command == "mcp":
        # Standard output carries only protocol messages: anything printed while serving,
        # by PhysRAG or a library it loads, goes to standard error.
        reader, writer = sys.stdin.buffer, sys.stdout.buffer
        with contextlib.redirect_stdout(sys.stderr):
            return mcp_command(args, sys.stderr, reader=reader, writer=writer)
    if args.command == "serve":
        return serve_command(args, sys.stdout, sys.stderr)
    if args.command == "quality":
        return quality_command(args, sys.stdout, sys.stderr)
    if args.command == "quality-sets":
        return quality_sets_command(args, sys.stdout)
    if args.command == "quality-oracle":
        return quality_oracle_command(args, sys.stdout, sys.stderr)
    if args.command == "overlay":
        return overlay_command(args, sys.stdout, sys.stderr)
    if args.command == "graph":
        return graph_command(args, sys.stdout)
    if args.command == "context":
        return context_command(args, sys.stdout)
    raise AssertionError(f"unhandled command: {args.command}")  # pragma: no cover
