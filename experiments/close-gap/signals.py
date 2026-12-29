"""New signals for the tenth round's learned ranker, and reranking only what is new (README.md, steps 1 and 2)

usage: python signals.py add <store> <repo root> <mathlib dir> <collected dir> <out dir> <old|new> <barred.jsonl>...
       python signals.py rerank <store> <cache dir> <repo root> <old scores dir> <out.jsonl> <shard> <shards> <pools.jsonl>...
       python signals.py scores <pools.jsonl> <scores dir> <out dir>

`add` copies the collected candidates of ranker.py, leaving out training questions that share an answer with a barred query,
and with `new` adds the new signals. Mathlib's source is read as text only. `rerank` scores only the pairs that no earlier run
scored, and `scores` gathers each pool's scores in the form ranker.py's `order` reads.
"""  # noqa: E501

from __future__ import annotations

import itertools
import json
import math
import re
import sys
import time
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "leanexplore-bench"))

from descriptions import open_lookup, say

from physrag.dense.records import name_words, statement_of

RERANKED = 30
GREEK = frozenset("αβγδεζηθικμνξπρστφχψω")
LONGEST = 120  # tokens of a query or statement compared in order
IDENTIFIER = re.compile(r"[^\W\d][\w'!?₀-₉]*(?:\.[^\W\d][\w'!?₀-₉]*)*")
TOKEN = re.compile(r"[A-Za-z][a-z]*|[A-Z]+(?![a-z])|\d+|[^\sA-Za-z\d_.()\[\]{},:]")
FORMAL = re.compile(r"[∀∃→↔≤≥≠∈∉⊆∑∏λ⊢=<>+*^]|:=")
NEW = (
    "uses_full",
    "uses_last",
    "uses_gap",
    "statement_order",
    "statement_pairs",
    "name_order",
    "last_named",
    "query_name_like",
    "query_formal",
)


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def counts(mathlib: Path) -> tuple[Counter[str], Counter[str]]:
    """How often each identifier is written in full, and how often each is the end of a longer one,
    as `hf.mono` ends in `mono`, in Mathlib's source."""
    whole: Counter[str] = Counter()
    ending: Counter[str] = Counter()
    for path in sorted((mathlib / "Mathlib").rglob("*.lean")):
        if path.is_symlink():
            continue
        for found in IDENTIFIER.findall(path.read_text(encoding="utf-8", errors="replace")):
            whole[found] += 1
            parts = found.split(".")
            for start in range(1, len(parts)):
                ending[".".join(parts[start:])] += 1
    return whole, ending


def normal(text: str) -> list[str]:
    """Words and symbols in order, a short name such as a variable written as `v`."""
    found = []
    for piece in TOKEN.findall(text)[:LONGEST]:
        short = len(piece) <= 2 and piece[0].isalpha() and not piece.isupper()
        found.append("v" if short or piece in GREEK else piece.lower())
    return found


def pairs(tokens: list[str]) -> set[tuple[str, str]]:
    return set(itertools.pairwise(tokens))


def signals(
    query: str, rows: list[int], name: dict[int, str], said: dict[int, list[str]], uses: Any
) -> dict[str, list[float]]:
    asked = normal(query)
    asked_pairs = pairs(asked)
    words = name_words(query).split()
    plain = query.split()
    name_like = len(plain) == 1 and bool(re.search(r"[._]|[a-z][A-Z]", plain[0]))
    found: dict[str, list[float]] = {column: [] for column in NEW}
    for row in rows:
        full = name[row]
        last = full.rsplit(".", 1)[-1]
        found["uses_full"].append(uses["full"](full))
        found["uses_last"].append(uses["last"](full))
        found["statement_order"].append(
            SequenceMatcher(None, asked, said[row], autojunk=False).ratio()
        )
        found["statement_pairs"].append(
            len(asked_pairs & pairs(said[row])) / len(asked_pairs) if asked_pairs else 0.0
        )
        found["name_order"].append(
            SequenceMatcher(None, words, name_words(full).split(), autojunk=False).ratio()
        )
        found["last_named"].append(float(any(w.strip("`,.?()") == last for w in plain)))
        found["query_name_like"].append(float(name_like))
        found["query_formal"].append(float(bool(FORMAL.search(query))))
    best = max(found["uses_last"], default=0.0)
    found["uses_gap"] = [best - value for value in found["uses_last"]]
    return found


def add(
    store: str, repo: str, mathlib: str, collected: str, out: str, arm: str, *barred: str
) -> None:
    if arm not in ("old", "new"):
        raise SystemExit("the arm is old or new")
    barred_names = {a["name"] for path in barred for q in read(Path(path)) for a in q["answers"]}
    uses: dict[str, Any] = {}
    name: dict[int, str] = {}
    said: dict[int, list[str]] = {}
    if arm == "new":
        lookup = open_lookup(store, repo)
        index = lookup.index
        rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
        name = {r: str(index.rows[r][4]) for r in rows}
        started = time.perf_counter()
        whole, ending = counts(Path(mathlib))
        sharing = Counter(n.rsplit(".", 1)[-1] for n in name.values())
        say(
            "counted uses in", round(time.perf_counter() - started), "s;", len(whole), "identifiers"
        )
        uses["full"] = lambda n: math.log1p(whole[n] + ending[n])
        uses["last"] = lambda n: math.log1p(
            (whole[last := n.rsplit(".", 1)[-1]] + ending[last]) / sharing[last]
        )
        said = {r: normal(statement_of(index.text(r))) for r in rows}
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    left = kept = 0
    for path in sorted(Path(collected).rglob("questions-*.jsonl")):
        part = np.load(
            path.with_name(path.name.replace("questions", "features")).with_suffix(".npz"),
            allow_pickle=False,
        )
        columns, x = part["columns"].tolist(), part["x"]
        about, blocks, at = [], [], 0
        for question in read(path):
            words = question["mode"] == "words"
            span = slice(at, at := at + len(question["rows"])) if words else None
            if question["source"] != "bench" and not barred_names.isdisjoint(question["right"]):
                left += 1
                continue
            kept += 1
            about.append(question)
            if span is None:
                continue
            block = x[span]
            if arm == "new":
                extra = signals(question["query"], question["rows"], name, said, uses)
                block = np.hstack([block, np.column_stack([extra[c] for c in NEW])])
            blocks.append(block)
        if at != len(x):
            raise SystemExit(f"{path.name}: the features don't match the questions")
        shard = path.stem.split("-", 1)[1]
        np.savez(
            folder / f"features-{shard}.npz",
            columns=np.array(columns + (list(NEW) if arm == "new" else [])),
            x=np.concatenate(blocks),
        )
        with (folder / f"questions-{shard}.jsonl").open("w", encoding="utf-8") as file:
            file.writelines(json.dumps(q, ensure_ascii=False) + "\n" for q in about)
    say(arm, "kept", kept, "questions; left out as sharing an answer with a barred query:", left)


def known_scores(folder: str) -> dict[tuple[str, str], dict[int, float]]:
    known: dict[tuple[str, str], dict[int, float]] = {}
    for path in sorted(Path(folder).rglob("*.jsonl")):
        for row in read(path):
            known.setdefault((row["source"], row["id"]), {}).update(
                zip(row["rows"], row["scores"], strict=True)
            )
    return known


def wanted(pool: dict[str, Any]) -> list[int]:
    return list(dict.fromkeys(pool["order"][:RERANKED] + pool["shipped"][:RERANKED]))


def rerank(
    store: str, cache: str, repo: str, old: str, out: str, shard: str, shards: str, *pools: str
) -> None:
    from physrag.dense.commands import MODELS_CACHE, LazyReranker
    from physrag.lookup.descriptions import load_descriptions
    from physrag.lookup.keyword import described

    known = known_scores(old)
    needed: dict[tuple[str, str], set[int]] = {}
    asked: dict[tuple[str, str], str] = {}
    for path in pools:
        for pool in read(Path(path)):
            key = (pool["source"], pool["id"])
            asked[key] = pool["query"]
            have = known.get(key, {})
            needed.setdefault(key, set()).update(r for r in wanted(pool) if r not in have)
    keys = sorted(key for key, rows in needed.items() if rows)
    say("questions with pairs to score", len(keys), "pairs", sum(len(needed[k]) for k in keys))
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    with Path(out).open("w", encoding="utf-8") as file:
        for key in keys[int(shard) :: int(shards)]:
            rows = sorted(needed[key])
            texts = [described(r, lookup.index.text(r), told) for r in rows]
            scores = reranker.scores(asked[key], texts)
            row = {"source": key[0], "id": key[1], "rows": rows, "scores": scores}
            file.write(json.dumps(row) + "\n")


def scores(pools: str, folder: str, out: str) -> None:
    known = known_scores(folder)
    Path(out).mkdir(parents=True, exist_ok=True)
    with (Path(out) / "scores-0.jsonl").open("w", encoding="utf-8") as file:
        for pool in read(Path(pools)):
            key = (pool["source"], pool["id"])
            rows = wanted(pool)
            have = known.get(key, {})
            if any(r not in have for r in rows):
                raise SystemExit(f"no score for some candidates of {key}")
            row = {"source": key[0], "id": key[1], "rows": rows, "scores": [have[r] for r in rows]}
            file.write(json.dumps(row | {"seconds": 0}) + "\n")


if __name__ == "__main__":
    {"add": add, "rerank": rerank, "scores": scores}[sys.argv[1]](*sys.argv[2:])
