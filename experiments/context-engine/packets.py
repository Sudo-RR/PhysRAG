"""How large evidence packets are, how fast they come, and what reading the source instead
would return, for the accepted answers of the tuning queries.

    python packets.py REPO V2_STORE GRAPH MATHLIB_GIT PHYSLIB_GIT OUT.json

For each distinct accepted answer the V2 index holds, it makes a packet at the default budget
with the graph, and compares its UTF-8 bytes with two ways an agent reads the statement
instead: the whole source file, and an 80-line read from the declaration's line, the limit
the subscription benchmark's agents had. A packet holds the complete signature, so neither
read is needed to get the statement; whether an agent still reads is not measured here.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import FILES, Side, show

from physrag.graph.store import load_graph
from physrag.lookup.context import ContextEngine
from physrag.lookup.quality import load_known_answers


def blob_sizes(git_dir: Path, commit: str, paths: list[str]) -> dict[str, bytes]:
    """Each path's file at ``commit``, read with git cat-file; nothing is run from it."""
    query = "".join(f"{commit}:{p}\n" for p in paths).encode()
    out = subprocess.run(  # noqa: S603
        ["git", f"--git-dir={git_dir}", "cat-file", "--batch"],  # noqa: S607
        input=query,
        capture_output=True,
        check=True,
    ).stdout
    files, at = {}, 0
    for path in paths:
        header_end = out.index(b"\n", at)
        header = out[at:header_end].split()
        if header[-1] == b"missing":
            at = header_end + 1
            continue
        size = int(header[2])
        files[path] = out[header_end + 1 : header_end + 1 + size]
        at = header_end + 1 + size + 1
    return files


def main() -> None:
    repo, store, graph_dir, mathlib_git, physlib_git = map(Path, sys.argv[1:6])
    out = Path(sys.argv[6])
    v2 = Side(repo, store)
    engine = ContextEngine(v2.index, load_graph(graph_dir))
    names = sorted(
        {
            answer
            for file in FILES
            for known in load_known_answers(repo / file, v2.order)
            if not known.held_out
            for answer in known.answers
        }
    )
    rows = [r for name in names for r in engine.rows(name)]
    commits = {str(c["source"]): str(c["commit"]) for c in v2.index.manifest["corpus"]}
    gits = {"mathlib": mathlib_git, "physlib": physlib_git}
    files: dict[str, dict[str, bytes]] = {}
    for source, git_dir in gits.items():
        paths = sorted({str(v2.index.rows[r][1]) for r in rows if v2.index.rows[r][0] == source})
        files[source] = blob_sizes(git_dir, commits[source], paths)
    engine.packet(rows[0])
    per, seconds = [], []
    for row in rows:
        source, path, line = (
            str(v2.index.rows[row][0]),
            str(v2.index.rows[row][1]),
            int(v2.index.rows[row][2]),
        )
        started = time.perf_counter()
        packet = engine.packet(row)
        seconds.append(time.perf_counter() - started)
        text = files[source].get(path)
        if text is None:
            continue
        lines = text.split(b"\n")
        window = b"\n".join(lines[max(line - 1, 0) : max(line - 1, 0) + 80])
        per.append(
            {
                "name": packet["name"],
                "packet": packet["bytes"],
                "prerequisites": len(packet["prerequisites"]),
                "doc_cut": packet["omitted"]["doc"],
                "file": len(text),
                "window80": len(window),
            }
        )

    def stats(key: str) -> dict[str, float]:
        values = [q[key] for q in per]
        return {
            "median": statistics.median(values),
            "p95": float(np.percentile(values, 95)),
            "total": sum(values),
        }

    summary = {
        "declarations": len(per),
        "packet": stats("packet"),
        "file": stats("file"),
        "window80": stats("window80"),
        "with_prerequisites": sum(q["prerequisites"] > 0 for q in per),
        "doc_cut": sum(q["doc_cut"] for q in per),
        "packet_ms": {
            "p50": round(1000 * statistics.median(seconds), 3),
            "p95": round(1000 * float(np.percentile(seconds, 95)), 3),
        },
    }
    show(json.dumps(summary, indent=1))
    out.write_text(
        json.dumps({"summary": summary, "declarations": per}, indent=1) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
