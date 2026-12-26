"""Text search (SQLite FTS5, standard library only) and grep.

Usage: python lexical.py WORK_DIR DATABASE SOURCES_DIR

`text` indexes name words and docstrings. `text+ops` adds statements, with operators spelled as in
Mathlib's names (`≤` is `le`), in queries too. Both use the weights and usage prior chosen on
PhysRAG's tuning queries; nothing is tuned here.
"""

import math
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import Pool
from pathlib import Path
from typing import Any

from common import load, save, say, words

WEIGHTS = {"text": (3, 2, 0), "text+ops": (3, 2, 1)}
PRIOR = 0.5
SHOWN = 20_000
"""The Writer's `run` tool shows the last this many characters of a command's output."""
FOLDERS = ("mathlib/Mathlib", "physlib/Physlib", "frontier/PhyslibFrontier")
SPELLED = (
    "≤ le < lt ≥ le > lt = eq ≠ ne ↔ iff ∈ mem ∉ notmem ∑ sum ∏ prod ∫⁻ lintegral ∫ integral "
    "• smul * mul + add / div ⁻¹ inv ^ pow ‖ norm ∃ exists ⨆ iSup ⨅ iInf ⊆ subset \u222a union "
    "∩ inter ∘ comp \u2a2f curl √ sqrt \u22a4 top ⊥ bot →L clm ≃ₗ linearequiv →ₗ linearmap ⁅ lie"
)
OPERATORS = dict(zip(SPELLED.split()[::2], SPELLED.split()[1::2], strict=True))
OPERATOR = re.compile("|".join(map(re.escape, sorted(OPERATORS, key=len, reverse=True))))
STOP = (
    "a an the of in on for to is are at by with and or that this it its as be if then from when "
    "which every each any all has have we over between into"
)


def spelled(text: str) -> str:
    return words(OPERATOR.sub(lambda m: f" {OPERATORS[m[0]]} ", text))


def build(rows: list[Any], database: Path) -> None:
    uses = Counter(w for row in rows for w in set(re.findall(r"[\w.']+", row[6])))
    database.unlink(missing_ok=True)
    connection = sqlite3.connect(database)
    connection.execute("create table d(id integer primary key, uses)")
    connection.execute(
        "create virtual table f using "
        "fts5(name, doc, stmt, content='', tokenize='porter unicode61')"
    )
    for i, row in enumerate(rows):
        used = uses[row[1]] + uses[row[1].split(".")[-1]]
        connection.execute("insert into d values(?,?)", (i, used))
        connection.execute(
            "insert into f(rowid, name, doc, stmt) values(?,?,?,?)",
            (i, words(row[1]), row[5], spelled(row[6])),
        )
    connection.commit()


def search(job: tuple[str, str, str]) -> tuple[list[int], float]:
    database, arm, query = job
    text = spelled(query) if WEIGHTS[arm][2] else words(query)
    stop = set(STOP.split())
    terms = [t for t in dict.fromkeys(text.split()) if t not in stop][:40]
    if not terms:
        return [], 0.0
    columns = "{name doc stmt}" if WEIGHTS[arm][2] else "{name doc}"
    match = f"{columns} : ({' OR '.join(f'"{t}"' for t in terms)})"
    start = time.perf_counter()
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    hits = connection.execute(
        "select f.rowid, bm25(f, ?, ?, ?) score, d.uses from f join d on d.id = f.rowid "
        "where f match ? order by score limit 400",
        (*WEIGHTS[arm], match),
    ).fetchall()
    hits.sort(key=lambda hit: hit[1] - PRIOR * math.log1p(hit[2]))
    return [hit[0] for hit in hits[:200]], time.perf_counter() - start


def grep(pattern: str, path: str, line: int, sources: Path) -> dict[str, Any]:
    """One grep over the three libraries. It finds the declaration if what the Writer would be
    shown has one of the first six lines of it."""
    command = [shutil.which("grep") or "grep", "-rnP", "--include=*.lean", "--", pattern, *FOLDERS]
    done = subprocess.run(command, cwd=sources, capture_output=True, check=False)  # noqa: S603
    output = done.stdout.decode("utf8", "replace")
    near = tuple(f"{path}:{n}:" for n in range(line, line + 6))
    shown = [hit.split("/", 1)[-1] for hit in output[-SHOWN:].split("\n")]
    found = any(hit.startswith(near) for hit in shown)
    return {"found": found, "shown": min(len(output), SHOWN), "full": len(output)}


def main(work: Path, database: Path, sources: Path) -> None:
    rows, queries = load(work / "corpus.json"), load(work / "queries.json")
    start = time.perf_counter()
    build(rows, database)
    size = database.stat().st_size >> 20
    say(f"index built in {time.perf_counter() - start:.0f} s, {size} MB")
    where = {row[1]: (row[2], row[3]) for row in rows}
    asked = [q for q in queries if q["set"] == "meaning"]
    with Pool(9) as pool, ThreadPoolExecutor(3) as threads:
        greps = threads.map(
            lambda q: grep(q["grep"], *where[q["answers"][0]], sources),
            asked,
        )
        found = {
            arm: pool.map(search, [(str(database), arm, q["query"]) for q in queries], chunksize=4)
            for arm in WEIGHTS
        }
        grepped = list(greps)
    save(work / "lexical.json", {arm: [hits for hits, _ in f] for arm, f in found.items()})
    save(work / "grep.json", grepped)
    shown = sorted(g["shown"] for g in grepped)
    say(
        f"grep: found {sum(g['found'] for g in grepped)} of {len(grepped)}, characters shown: "
        f"median {shown[len(shown) // 2]}, mean {sum(shown) // len(shown)}, "
        f"cut {sum(g['full'] > SHOWN for g in grepped)}"
    )
    single, sizes = [], []
    for q in queries:
        if q["set"] != "docstring":
            hits, seconds = search((str(database), "text+ops", q["query"]))
            single.append(seconds * 1000)
            shown_rows = [rows[i] for i in hits[:10]]
            sizes.append(sum(len(f"{r[1]} : {r[6][:300]}\n  {r[2]}:{r[3]}\n") for r in shown_rows))
    single.sort()
    sizes.sort()
    say(f"text+ops, one at a time: p50 {single[63]:.0f} ms, p95 {single[119]:.0f} ms")
    say(f"text+ops, characters for 10 hits: median {sizes[63]}, most {sizes[-1]}")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:4]))
