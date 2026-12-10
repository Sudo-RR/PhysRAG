"""``physrag graph build`` and ``physrag graph check``.

Imported only when a graph command runs, because the graph needs NumPy (the ``dense`` extra).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, TextIO

from physrag.graph.city import CityError, open_bundle
from physrag.graph.join import check_revisions, declared_coverage, join_rows
from physrag.graph.store import GraphError, build_graph, load_graph
from physrag.registry.models import Source


def run_build(bundle_path: Path, out_dir: Path, sources: tuple[Source, ...], out: TextIO) -> int:
    """Check a City bundle, then build and save its graph."""
    try:
        bundle = open_bundle(bundle_path)
        by_id = {source.id: source for source in sources}
        missing = [library.source for library in bundle.libraries if library.source not in by_id]
        if missing:
            raise GraphError(f"not in the registry: {', '.join(missing)}")
        report = build_graph(
            bundle,
            out_dir,
            roots={key: tuple(root.module for root in s.roots) for key, s in by_id.items()},
            excludes={key: tuple(s.exclude) for key, s in by_id.items()},
        )
        graph = load_graph(out_dir)
    except (CityError, GraphError) as error:
        out.write(f"error: {error}\n")
        return 1
    for source, counts in report.libraries.items():
        out.write(
            f"{source}: {counts['declarations']:,} declarations and {counts['references']:,} "
            f"references kept; {counts['excludedDeclarations']:,} declarations and "
            f"{counts['excludedReferences']:,} references of excluded modules left out\n"
        )
    counts = graph.manifest["counts"]
    out.write(
        f"Wrote {out_dir.as_posix()}: {counts['nodes']:,} nodes, {counts['edges']:,} edges, "
        f"{graph.bytes_on_disk():,} bytes, in {report.seconds:.0f}s; {graph.digest}\n"
    )
    return 0


def run_check(graph_dir: Path, index_dir: Path | None, as_json: bool, out: TextIO) -> int:
    """Check a saved graph and, given an index, join the index's rows to it."""
    from physrag.dense.index import DenseIndex, DenseIndexError
    from physrag.dense.store import StoreError, live_index

    document: dict[str, Any] = {}
    try:
        started = time.perf_counter()
        graph = load_graph(graph_dir)
        document["graph"] = {
            "digest": graph.digest,
            "counts": graph.manifest["counts"],
            "libraries": graph.manifest["libraries"],
            "bytes": graph.bytes_on_disk(),
            "seconds": round(time.perf_counter() - started, 2),
        }
        if index_dir is not None:
            index = DenseIndex(live_index(index_dir))
            check_revisions(graph, index.manifest["corpus"])
            join = join_rows(graph, index.rows)
            document["join"] = {
                "index": index.manifest["digest"],
                "rows": join.rows,
                "joined": join.joined,
                "missing": join.missing,
                "duplicateRows": join.duplicates,
                "pathMismatches": join.path_mismatches,
                "declarations": declared_coverage(graph, join),
            }
    except (GraphError, DenseIndexError, StoreError) as error:
        out.write(f"error: {error}\n")
        return 1
    if as_json:
        out.write(json.dumps(document, indent=2, sort_keys=True) + "\n")
        return 0
    g = document["graph"]
    out.write(
        f"Graph {g['digest']}: {g['counts']['nodes']:,} nodes, {g['counts']['edges']:,} edges, "
        f"{g['bytes']:,} bytes; checked in {g['seconds']}s.\n"
    )
    for source, library in g["libraries"].items():
        out.write(f"  {source} {str(library['revision'])[:12]}\n")
    if "join" in document:
        j = document["join"]
        out.write(f"Index {j['index']}: {j['rows']:,} rows.\n")
        for source in sorted(set(j["joined"]) | set(j["missing"])):
            out.write(
                f"  {source}: {j['joined'].get(source, 0):,} rows join a node by exact name, "
                f"{j['missing'].get(source, 0):,} do not\n"
            )
        out.write(
            f"  {j['duplicateRows']:,} rows share a name with another row; "
            f"{j['pathMismatches']:,} joined rows name another file\n"
        )
    return 0
