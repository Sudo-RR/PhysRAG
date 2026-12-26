"""How high the Writer's search ranks the declaration asked for, on fresh.tsv: MRR@10 and more.

Usage: python mrr.py PROJECT WRITER > mrr.log
PROJECT is laid out as a Writer's project (PhyslibFrontier/ and .lake/packages/{mathlib,Physlib});
WRITER is the folder of its declarations.py. Each target is asked for by meaning, by name (its last
part, as someone who forgets the namespace would) and by type with other variable names. Only the
target itself counts. For names, grep looks for the line that declares it, in the order grep prints.
"""

import csv
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KINDS = "theorem|lemma|def|abbrev|instance|structure|class|inductive"
DRAWS = 10_000


def interval(values: list[float]) -> str:
    rng = random.Random(1)  # noqa: S311
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(DRAWS))
    return f"{sum(values) / n:.3f} [{means[DRAWS // 40]:.3f}, {means[-DRAWS // 40 - 1]:.3f}]"


def grep(name: str) -> list[str]:
    pattern = rf"\b({KINDS}) +(_root_\.)?([^ ]*\.)?{re.escape(name)}([ :({{\[]|$)"
    folders = [
        ".lake/packages/mathlib/Mathlib",
        ".lake/packages/Physlib/Physlib",
        "PhyslibFrontier",
    ]
    command = [shutil.which("grep") or "grep", "-rnE", "--include=*.lean", "-e", pattern, *folders]
    done = subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    return [
        ":".join(line.split(":")[:2]) for line in done.stdout.decode("utf8", "replace").split("\n")
    ]


def main(project: Path, writer: Path) -> None:
    lines = (HERE / "fresh.tsv").read_text("utf8").splitlines()[1:]
    rows = list(csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE))
    sys.path.insert(0, str(writer))
    import declarations

    os.chdir(project)
    declarations.search("warm up")
    ranks: dict[str, list[int]] = {}
    seconds, characters = [], []
    for name, meaning, kind in rows:
        for form, query in (("meaning", meaning), ("name", name.split(".")[-1]), ("type", kind)):
            start = time.perf_counter()
            shown = declarations.search(query)
            seconds.append(time.perf_counter() - start)
            characters.append(len(shown))
            found = [line.split(" : ")[0] for line in shown.split("\n")[::2]]
            place = dict(zip(found, shown.split("\n")[1::2], strict=False)).get(name, "").strip()
            ranks.setdefault(form, []).append(found.index(name) + 1 if name in found else 0)
            if form == "name":
                hits = grep(query)
                where = place or next(iter(where_is(declarations, name)), "")
                ranks.setdefault("name, by grep", []).append(
                    hits.index(where) + 1 if where in hits[:10] else 0
                )
    out = sys.stdout.write
    out(f"{len(rows)} targets\n")
    for form, found in ranks.items():
        n = len(found)
        out(
            f"{form}: MRR@10 {interval([1 / r if r else 0 for r in found])}, "
            f"nDCG@10 {sum(1 / math.log2(1 + r) for r in found if r) / n:.3f}, "
            f"in top 1/5/10: {sum(0 < r <= 1 for r in found) / n:.0%} "
            f"{sum(0 < r <= 5 for r in found) / n:.0%} {sum(r > 0 for r in found) / n:.0%}\n"
        )
    kinds = {"Mathlib": rows[:29], "Physlib": rows[29:59], "Frontier": rows[59:]}
    start = 0
    for library, part in kinds.items():
        text = ", ".join(
            f"{form} {sum(1 / r for r in found[start : start + len(part)] if r) / len(part):.3f}"
            for form, found in ranks.items()
            if "grep" not in form
        )
        out(f"{library} ({len(part)}): MRR@10 {text}\n")
        start += len(part)
    best = [
        max((1 / r if r else 0) for r in three)
        for three in zip(*(ranks[f] for f in ("meaning", "name", "type")), strict=True)
    ]
    out(f"found in the top 10 by at least one of the three: {sum(b > 0 for b in best)}\n")
    seconds.sort()
    out(
        f"seconds a search: median {seconds[len(seconds) // 2]:.2f}, "
        f"95th percentile {seconds[len(seconds) * 95 // 100]:.2f}; "
        f"characters shown: mean {sum(characters) // len(characters)}\n"
    )


def where_is(declarations, name: str) -> list[str]:  # type: ignore[no-untyped-def]
    """Where the index has the target, for a target the search missed."""
    import sqlite3

    with sqlite3.connect(declarations.INDEX) as db:
        found = db.execute(
            "select shown from found where found match ?", (f'name : "{declarations.words(name)}"',)
        )
        return [s.split("\n")[1].strip() for (s,) in found if s.startswith(f"{name} : ")]


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:3]))
