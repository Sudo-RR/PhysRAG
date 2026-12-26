"""PhysRAG and the Writer's find_declaration on the same queries and libraries (README.md).

usage: python compare.py index <old store> <cache dir> <repo root> <frontier clone> <out index>
       python compare.py run <index> <cache dir> <repo root> <project> <declarations.py's folder>
                             <corpus.jsonl> <development.jsonl> <out.jsonl> <shard> <shards>
       python compare.py report <development.jsonl> <run.jsonl>

The libraries, queries and descriptions are untrusted data: they are only read,
embedded, scored and compared.
"""

from __future__ import annotations

import copy
import csv
import importlib
import json
import os
import random
import sys
import time
from pathlib import Path
from statistics import mean, median
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
FRONTIER = "https://github.com/physlib-community/PhyslibFrontier.git"  # only a name: read locally
PINS = {
    "mathlib": "58f6e1abecd1dd1ec62c854c5c1d0aa266502bcf",
    "physlib": "936d36f9f48a6fb8d99566377351d4b2b2ba2bef",
}
FOLDERS = {
    "mathlib": ".lake/packages/mathlib/",
    "physlib": ".lake/packages/Physlib/",
    "frontier": "PhyslibFrontier/",
}
RERANKED = 20


def say(*parts: object) -> None:
    sys.stdout.write(" ".join(str(part) for part in parts) + "\n")
    sys.stdout.flush()


def lines(path: str | Path) -> list[Any]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]


def registry_and_order(repo: str) -> tuple[Any, Any]:
    """The repository's registry and lookup order, with Frontier added for this test."""
    from physrag.lookup.order import load_order
    from physrag.registry.loader import parse_registry

    config = Path(repo) / "config"
    document = yaml.safe_load((config / "sources.yaml").read_text(encoding="utf-8"))
    template = next(source for source in document["sources"] if source["id"] == "physlib")
    frontier = {
        **copy.deepcopy(template),
        "id": "frontier",
        "url": FRONTIER,
        "ref": "refs/heads/pin",
        "roots": [{"tier": template["roots"][0]["tier"], "module": "PhyslibFrontier"}],
        "exclude": [],
    }
    document["sources"].append(frontier)
    registry = parse_registry(yaml.safe_dump(document))
    order = yaml.safe_load((config / "lookup.yaml").read_text(encoding="utf-8"))
    order["libraries"].insert(
        0,
        {
            "id": "frontier",
            "name": "Frontier",
            "roots": [{"source": "frontier", "module": "PhyslibFrontier"}],
        },
    )
    path = Path(os.environ.get("RUNNER_TEMP", ".")) / f"order-{os.getpid()}.yaml"
    path.write_text(yaml.safe_dump(order), encoding="utf-8")
    return registry, load_order(path, registry)


def index(store: str, cache: str, repo: str, frontier: str, out: str) -> None:
    from physrag.dense.commands import MODELS_CACHE, index_model, load_embedder
    from physrag.dense.index import DenseIndex, build
    from physrag.dense.store import live_index
    from physrag.registry.urls import comparable_url
    from physrag.resolve.git import RemoteCache

    registry, _ = registry_and_order(repo)
    old = DenseIndex(live_index(Path(store)), verify=True)
    tokens = int(old.manifest["parameters"]["max_tokens"])
    embedder = load_embedder(index_model(old), Path(cache) / MODELS_CACHE, tokens, 1, None)
    remotes = RemoteCache(
        Path(cache) / "snapshots",
        protocols=("https", "file"),
        url_map={comparable_url(FRONTIER): Path(frontier).resolve().as_uri()},
        partial=False,
    )
    manifest = build(
        embedder,
        registry.sources,
        remotes,
        Path(out),
        commits=PINS,
        previous=old,
        progress=lambda done, total: say(done, "of", total) if done % 2000 == 0 else None,
    )
    say(manifest["count"], [(c["source"], c["commit"], c["rows"]) for c in manifest["corpus"]])


def questions(queries: str) -> list[dict[str, Any]]:
    """Both sets: who is asked for, where, and how."""
    asked = [
        {
            "set": "bench",
            "id": q["id"],
            "cell": q["bucket"],
            "library": "mathlib",
            "query": q["query"].strip(),
            "right": [a["name"] for a in q["answers"] if a["grade"] >= 2],
        }
        for q in lines(queries)
    ]
    text = (HERE / "fresh.tsv").read_text(encoding="utf-8").splitlines()[1:]
    rows = list(csv.reader(text, delimiter="\t", quoting=csv.QUOTE_NONE))
    if len(rows) != 89:
        raise SystemExit("fresh.tsv has changed")
    for at, (name, meaning, kind) in enumerate(rows):
        library = "mathlib" if at < 29 else "physlib" if at < 59 else "frontier"
        for form, query in (("meaning", meaning), ("name", name.split(".")[-1]), ("type", kind)):
            asked.append(
                {
                    "set": "fresh",
                    "id": f"{name}|{form}",
                    "cell": f"{library}, {form}",
                    "library": library,
                    "query": query,
                    "right": [name],
                }
            )
    return asked


def run(
    index_dir: str,
    cache: str,
    repo: str,
    project: str,
    writer: str,
    corpus: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
) -> None:
    from physrag.dense.commands import LazyReranker, index_model, query_embedder
    from physrag.dense.index import DenseIndex
    from physrag.lookup.engine import Lookup, answer_json
    from physrag.lookup.keyword import DEPTH, KeywordIndex, fuse, keyword_indexes

    mine = questions(queries)[int(shard) :: int(shards)]
    known: dict[str, str] = {}
    with Path(corpus).open(encoding="utf-8") as entries:
        for line in entries:
            entry = json.loads(line)
            told = f"{entry['informal_name'] or ''}\n{entry['informal_description'] or ''}".strip()
            if told:
                known.setdefault(".".join(map(str, entry["name"])), told)

    registry, order = registry_and_order(repo)
    index = DenseIndex(Path(index_dir).resolve(), verify=True)
    lookup = Lookup(index, order, registry.sources)
    embedder = query_embedder(index, index_model(index), threads=None, cache_dir=Path(cache))
    reranker = LazyReranker(threads=None, cache_dir=Path(cache).resolve())
    keyword = keyword_indexes(lookup, {})
    name = [str(row[4]) for row in index.rows]
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]

    def read(row: int, *, described: bool) -> str:
        told = known.get(name[row]) if described and index.rows[row][0] == "mathlib" else None
        return f"{told}\n{index.text(row)}" if told else index.text(row)

    told_keyword = {
        **keyword,
        "mathlib": KeywordIndex((r, name[r], read(r, described=True)) for r in rows),
    }
    say("Mathlib rows", len(rows), "described", sum(name[r] in known for r in rows))

    sys.path.insert(0, str(Path(writer).resolve()))
    find = importlib.import_module("declarations")
    find.SHOWN = 400  # enough to take ten from one library; the agent sees the first ten
    plain_entry = find.entry

    def described_entry(path: str, line: int, n: str, doc: str, statement: str) -> Any:
        told = known.get(n, "") if path.startswith(FOLDERS["mathlib"]) else ""
        return plain_entry(path, line, n, f"{told} {doc}".strip(), statement)

    out_path = Path(out).resolve()
    os.chdir(project)
    finders = {}
    for arm, entry in (("find", plain_entry), ("find + descriptions", described_entry)):
        finders[arm] = find.PACKAGES / f".{arm.replace(' ', '')}.sqlite"
        find.entry, find.INDEX = entry, finders[arm]
        find.search("warm up")

    with out_path.open("w", encoding="utf-8") as file:
        for q in mine:
            arms: dict[str, list[str]] = {}
            seconds: dict[str, float] = {}
            size: dict[str, int] = {}
            for arm, path in finders.items():
                find.INDEX = path
                started = time.perf_counter()
                shown = find.search(q["query"]).split("\n")
                seconds[arm] = time.perf_counter() - started
                pairs = list(zip(shown[::2], shown[1::2], strict=False))
                names = [head.split(" : ")[0] for head, _ in pairs]
                here = [place.strip().startswith(FOLDERS[q["library"]]) for _, place in pairs]
                arms[arm] = [n for n, ok in zip(names, here, strict=True) if ok][:10]
                arms[f"{arm}, mixed"] = names[:10]
                size[arm] = len("\n".join(shown[:20]))

            started = time.perf_counter()
            text = q["query"]
            vector = embedder.embed([text], query=True)
            answer = lookup.find(
                text, mathematics=False, per_library=DEPTH, embed=lambda _, v=vector: v
            )
            seconds["physrag"] = time.perf_counter() - started
            as_served = lookup.find(text, mathematics=False, embed=lambda _, v=vector: v)
            size["physrag"] = len(json.dumps(answer_json(as_served, index), ensure_ascii=False))
            meaning = next(
                [h.row for h in g.hits] for g in answer.groups if g.library.id == q["library"]
            )
            arms["physrag"] = [name[r] for r in meaning[:10]]
            for arm, words, described in (
                ("physrag combined", keyword, False),
                ("physrag combined + descriptions", told_keyword, True),
            ):
                found = meaning
                started = time.perf_counter()
                if answer.mode == "words":
                    head = fuse(meaning, words[q["library"]].best(text))[:RERANKED]
                    texts = [read(r, described=described) for r in head]
                    scores = dict(zip(head, reranker.scores(text, texts), strict=True))
                    found = sorted(head, key=scores.__getitem__, reverse=True)
                seconds[arm] = time.perf_counter() - started  # for one library
                arms[arm] = [name[r] for r in found[:10]]
            row = {k: q[k] for k in ("set", "id", "cell")}
            row |= {"arms": arms, "seconds": seconds, "size": size}
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def interval(cells: list[list[float]]) -> str:
    """The 95% bootstrap interval of the mean of the cells' means, times 100."""
    rng = random.Random(1)  # noqa: S311
    draws = sorted(
        mean(sum(rng.choices(cell, k=len(cell))) / len(cell) for cell in cells) for _ in range(4000)
    )
    return f"{100 * draws[100]:.1f} to {100 * draws[-101]:.1f}"


def report(queries: str, results: str) -> None:
    asked = {(q["set"], q["id"]): q for q in questions(queries)}
    found = {(r["set"], r["id"]): r for r in lines(results)}
    if found.keys() != asked.keys():
        raise SystemExit("the results don't cover exactly the queries")
    names = list(next(iter(found.values()))["arms"])

    def score(key: tuple[str, str], arm: str) -> float:
        right = set(asked[key]["right"])
        ranks = [at for at, n in enumerate(found[key]["arms"][arm], 1) if n in right]
        return 1 / ranks[0] if ranks else 0.0

    for part in ("fresh", "bench"):
        cells: dict[str, list[tuple[str, str]]] = {}
        for key, q in asked.items():
            if key[0] == part:
                cells.setdefault(q["cell"], []).append(key)
        say(f"\n## {part}: {sum(map(len, cells.values()))} queries\n")
        for arm in names:
            values = [[score(key, arm) for key in keys] for keys in cells.values()]
            top = mean(mean(v > 0 for v in cell) for cell in values)
            line = [
                f"{100 * mean(map(mean, values)):.1f} ({interval(values)})",
                f"top 10 {top:.0%}",
            ]
            for other in ("find", "find + descriptions"):
                gap = [[score(k, arm) - score(k, other) for k in keys] for keys in cells.values()]
                line.append(f"minus {other} {100 * mean(map(mean, gap)):+.1f} ({interval(gap)})")
            say(f"{arm}:", "; ".join(line))
            by_cell = zip(cells, values, strict=True)
            say("   ", {cell: round(100 * mean(v), 1) for cell, v in by_cell})
    for what in ("seconds", "size"):
        say(
            what,
            {
                arm: round(median(r[what][arm] for r in found.values()), 2)
                for arm in next(iter(found.values()))[what]
            },
        )


if __name__ == "__main__":
    {"index": index, "run": run, "report": report}[sys.argv[1]](*sys.argv[2:])
