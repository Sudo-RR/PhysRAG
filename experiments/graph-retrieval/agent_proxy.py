"""Section 8, preliminary proxy: how many bytes of tool responses a fixed, scripted discovery
policy reads before it finds a benchmark answer, with three tool sets. NOT an agent, NOT
tokens, NOT inference cost: it measures tool-response sizes only, which an agent would have to
read as input. A real-agent harness (agent_harness.py) is separate and was not run.

Arms, identical tasks and success criterion:
  A  grep + file reads over the pinned source trees (git grep on the commit, read-only);
  B  PhysRAG lookup (one call) + file reads;
  C  PhysRAG lookup re-ranked with the graph score (Mathlib only, as physrag quality --graph)
     + file reads.
Policy: make the arm's search call(s); then read, in the order shown, the source around each
listed declaration (40 lines from its line) until one is an accepted answer, at most READS
reads. Success: an accepted answer was read. Expenditure counts every byte returned, including
failed tasks.

usage: python -I agent_proxy.py <store> <repo> <vectors> <graph dir> <mathlib.git> <physlib.git>
  <out json> [weight]
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from common import F_TAUCETI, TYPE, Setup, show

from physrag.benchmark.common import clean
from physrag.dense.index import Hit
from physrag.lookup.engine import CANDIDATES, namespace_first

store, repo, vectors, graph_dir, mathlib_git, physlib_git, out = (Path(a) for a in sys.argv[1:8])
WEIGHT = float(sys.argv[8]) if len(sys.argv) > 8 else 0.03  # physrag.graph.rank.WEIGHT
GRAPH_LIBRARIES = {"mathlib"}  # physrag.graph.rank.LIBRARIES
SHOWN, READS, CONTEXT, GREP_LINES, GREP_TERMS = 5, 5, 40, 100, 3
st = Setup(store, repo, vectors, graph_dir, held_out=True)
g = st.g
tau = (g.flags & F_TAUCETI) > 0
commits = {str(c["source"]): str(c["commit"]) for c in st.index.manifest["corpus"]}
gits = {"mathlib": mathlib_git, "physlib": physlib_git}
STOP = {
    "the",
    "a",
    "an",
    "of",
    "and",
    "or",
    "for",
    "to",
    "in",
    "on",
    "is",
    "are",
    "be",
    "with",
    "by",
    "as",
    "that",
    "this",
    "from",
    "into",
    "over",
    "under",
    "its",
    "which",
    "when",
    "then",
    "there",
    "their",
    "any",
    "each",
    "every",
    "all",
    "some",
    "not",
    "no",
    "if",
    "two",
    "one",
}


def git(source: str, *args: str) -> str:
    # git, from PATH, reads the local caches of the pinned commits; it runs nothing from them.
    result = subprocess.run(  # noqa: S603
        [  # noqa: S607
            "git",
            f"--git-dir={gits[source]}",
            "-c",
            "core.longpaths=true",
            *args,
        ],
        capture_output=True,
        check=False,
        timeout=600,
    )
    # git grep exits 1 when nothing matches; anything else above 0 is an error to stop on.
    if result.returncode not in (0, 1):
        raise SystemExit(result.stderr.decode("utf-8", errors="replace").strip())
    return result.stdout.decode("utf-8", errors="replace")


_files: dict[tuple[str, str], list[str]] = {}


def read(source: str, path: str, line: int) -> str:
    key = (source, path)
    if key not in _files:
        _files[key] = git(source, "show", f"{commits[source]}:{path}").split("\n")
    lines = _files[key]
    start = max(0, line - 1)
    return "\n".join(lines[start : start + CONTEXT]) + "\n"


def library_source(library: str) -> str:
    return "mathlib" if library == "mathlib" else "physlib"


EXCLUDED = [":(exclude)PhyslibAlpha/Mathematics/TauCeti/*"]  # the registry's Tau Ceti exclusion


def roots_of(library: str) -> list[str]:
    for lib in st.order.libraries:
        if lib.id == library:
            paths = [f"{r.module.replace('.', '/')}/*" for r in lib.roots]
            return paths + (EXCLUDED if library_source(library) == "physlib" else [])
    raise KeyError(library)


def render(rows: list[int]) -> str:
    """The lookup's own text form for one library's hits."""
    text = []
    for rank, row in enumerate(rows, start=1):
        _, path, line, kind, name = st.rows[row]
        text.append(f"{rank:>4}  {kind} {clean(str(name))}  {clean(str(path), 300)}:{line}\n")
    return "".join(text)


def graph_ranked(i: int, library: str) -> list[int]:
    code = st.lib_code[library]
    base = st.ranked(i, library)
    if library not in GRAPH_LIBRARIES:
        return base.tolist()[:CANDIDATES]
    nodes = st.row_node[base[:10]]
    ok = nodes >= 0
    w = (1.0 / np.arange(1, 11))[ok]
    nodes = nodes[ok]
    starts, ends = g.out_indptr[nodes], g.out_indptr[nodes + 1]
    lengths = ends - starts
    rows: dict[int, float] = {}
    if int(lengths.sum()):
        owner = np.repeat(np.arange(len(nodes)), lengths)
        pos = np.arange(int(lengths.sum())) + np.repeat(
            starts - np.r_[0, np.cumsum(lengths)[:-1]], lengths
        )
        keep = ((g.out_kinds[pos] & TYPE) > 0) & ~tau[g.out_indices[pos]]
        owner, nb = owner[keep], g.out_indices[pos[keep]].astype(np.int64)
        uniq, inv = np.unique(nb, return_inverse=True)
        sums = np.bincount(inv, weights=w[owner])
        for node, value in zip(uniq.tolist(), sums.tolist(), strict=True):
            for r in st.node_rows.get(node, ()):
                if st.row_lib[r] == code:
                    rows[r] = max(rows.get(r, 0.0), value)
    top = max(rows.values(), default=0.0)
    base_set = set(base.tolist())
    extra = sorted((r for r in rows if r not in base_set), key=lambda r: (-rows[r], r))[:200]
    cands = base.tolist() + extra
    cos = st.S[i]
    score = [cos[r] + (WEIGHT * rows.get(r, 0.0) / top if top else 0.0) for r in cands]
    order = sorted(range(len(cands)), key=lambda j: (-score[j], cands[j]))
    hits = [Hit(cands[j], float(score[j])) for j in order]
    return [h.row for h in namespace_first(hits, st.names.__getitem__, len(hits))][:CANDIDATES]


def verify(i: int, rows: list[int]) -> tuple[bool, int, int]:
    """Read listed declarations in order until an accepted one; returns success, bytes, reads."""
    total = reads = 0
    for row in rows[:READS]:
        source, path, line = str(st.rows[row][0]), str(st.rows[row][1]), int(st.rows[row][2])
        total += len(read(source, path, line).encode("utf-8"))
        reads += 1
        if row in st.accepted[i]:
            return True, total, reads
    return False, total, reads


# A POSIX extended expression, as git grep -E reads it: no (?: groups, and ] first in a class.
DECL = (
    r"^\s*(@\[[^]]*\]\s*)?((private|protected|noncomputable|nonrec)\s+)*"
    r"(theorem|lemma|def|abbrev|structure|class|instance|inductive)\s+"
)


def grep_arm(i: int, query: str, library: str) -> tuple[bool, int, int, int]:
    """Grep for declarations whose line holds the query's longest words, capped at
    GREP_LINES lines per call, then read matches in order."""
    source = library_source(library)
    words = sorted(
        {w for w in re.findall(r"[A-Za-z][A-Za-z0-9_']{3,}", query) if w.lower() not in STOP},
        key=lambda w: (-len(w), w),
    )[:GREP_TERMS]
    total, calls, matches = 0, 0, []
    for word in words:
        output = git(
            source,
            "grep",
            "-n",
            "-i",
            "-E",
            DECL + r".*" + re.escape(word),
            commits[source],
            "--",
            *roots_of(library),
        )
        lines = [ln.split(":", 1)[1] for ln in output.splitlines()[:GREP_LINES] if ":" in ln]
        calls += 1
        total += len("\n".join(lines).encode("utf-8"))
        for ln in lines:
            path, num, _text = ln.split(":", 2)
            matches.append((path, int(num)))
    # Map matches back to rows to tell success: a read at an accepted row's path and line.
    accepted = {(str(st.rows[r][1]), int(st.rows[r][2])) for r in st.accepted[i]}
    seen, reads = set(), 0
    for path, num in matches:
        if (path, num) in seen:
            continue
        seen.add((path, num))
        if reads >= READS:
            break
        total += len(read(source, path, num).encode("utf-8"))
        reads += 1
        if (path, num) in accepted:
            return True, total, calls, reads
    return False, total, calls, reads


results = []
t = time.perf_counter()
for i, (file, known) in enumerate(st.queries):
    if not st.accepted[i]:
        continue
    lib = known.library
    # The lookup answers with every library's first SHOWN hits; the policy then reads the
    # answer library's hits in order (it is assumed to know which library it wants).
    b_lists = {name: st.ranked(i, name, SHOWN).tolist() for name in st.lib_code}
    b_text = "".join(f"\n{name}\n" + render(rows_) for name, rows_ in b_lists.items())
    b_ok, b_bytes, b_reads = verify(i, b_lists[lib])
    c_lists = {name: graph_ranked(i, name)[:SHOWN] for name in st.lib_code}
    c_text = "".join(f"\n{name}\n" + render(rows_) for name, rows_ in c_lists.items())
    c_ok, c_bytes, c_reads = verify(i, c_lists[lib])
    a_ok, a_bytes, a_calls, a_reads = grep_arm(i, known.query, lib)
    results.append(
        {
            "i": i,
            "file": file,
            "library": lib,
            "A": {"ok": a_ok, "bytes": a_bytes, "calls": a_calls + a_reads},
            "B": {"ok": b_ok, "bytes": len(b_text.encode()) + b_bytes, "calls": 1 + b_reads},
            "C": {"ok": c_ok, "bytes": len(c_text.encode()) + c_bytes, "calls": 1 + c_reads},
        }
    )
    if len(results) % 100 == 0:
        show(f"{len(results)} tasks in {time.perf_counter() - t:.0f}s")
for arm in "ABC":
    ok = sum(r[arm]["ok"] for r in results)
    total = sum(r[arm]["bytes"] for r in results)
    calls = sum(r[arm]["calls"] for r in results)
    show(
        f"arm {arm}: {ok}/{len(results)} found; {total:,} response bytes in all; {calls} tool "
        f"calls; "
        f"{total / max(ok, 1):,.0f} bytes per success"
    )
out.write_text(
    json.dumps(
        {
            "weight": WEIGHT,
            "shown": SHOWN,
            "reads": READS,
            "context": CONTEXT,
            "grepLines": GREP_LINES,
            "grepTerms": GREP_TERMS,
            "results": results,
        }
    ),
    encoding="utf-8",
)
