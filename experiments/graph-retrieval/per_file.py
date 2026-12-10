"""Per query file, MRR@10 change and improved/worsened counts for each configuration of an
exp_grid run, against its baseline (the first result, no weights).

usage: python -I per_file.py <exp_grid json>
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path


def show(*parts: object) -> None:
    sys.stdout.write(" ".join(str(p) for p in parts) + "\n")


data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
files = defaultdict(list)
for q in data["queries"]:
    files[Path(q["file"]).stem].append(str(q["i"]))


def rr(rank: int | None) -> float:
    return 1.0 / rank if rank else 0.0


base = data["results"][0]["ranks"]
for result in data["results"][1:]:
    cells = []
    for stem, ids in files.items():
        d = sum(rr(result["ranks"][i]) - rr(base[i]) for i in ids) / len(ids)
        up = sum(rr(result["ranks"][i]) > rr(base[i]) for i in ids)
        down = sum(rr(result["ranks"][i]) < rr(base[i]) for i in ids)
        cells.append(f"{stem} {d:+.4f} (+{up} -{down})")
    show(f"{json.dumps(result['weights']):34}", " | ".join(cells))
