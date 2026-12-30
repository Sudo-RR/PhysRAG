"""Step 3: does a larger search model find more answers? A fast test on a sample of Mathlib (README.md)

usage: python dense.py sample <store> <cache dir> <repo root> <out.jsonl> <others> <queries.jsonl>...
       python dense.py embed <sample.jsonl> <server> <out.npz> <shard> <shards>
       python dense.py score <store> <cache dir> <repo root> <sample.jsonl> <qwen dir> <fifth dir> <server> <queries.jsonl>...

The sample is every answer of the queries and `others` other Mathlib declarations, drawn at random. Every arm searches only the
sample, so its scores are higher than on all of Mathlib; only the arms' differences mean anything. Texts are untrusted: they are
only sent to a model on this machine.
"""  # noqa: E501

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from probe import post, read

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "leanexplore-bench"))

from descriptions import embedder_for, open_lookup, say

from physrag.dense.commands import MODELS_CACHE
from physrag.dense.records import statement_of
from physrag.lookup.descriptions import load_descriptions

SHORT = 400  # characters of name and description, as LeanExplore embeds its descriptions
LONG = 1000  # characters of description and text, the fifth round's vectors' text
ASK = "Instruct: Given a Mathlib search query, retrieve the Lean declaration it asks for\nQuery: "
FIELDS = ("short", "long")


def sample(store: str, cache: str, repo: str, out: str, others: str, *queries: str) -> None:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    row_of = {str(lookup.index.rows[r][4]): r for r in rows}
    wanted = {
        a["name"] for path in queries for q in read(path) for a in q["answers"] if a["grade"] >= 2
    }
    answers = {row_of[n] for n in wanted if n in row_of}
    rest = sorted(set(rows) - answers)
    chosen = sorted(answers | set(random.Random(1).sample(rest, int(others))))  # noqa: S311
    say("answers held", len(answers), "of", len(wanted), "; sample", len(chosen))
    with Path(out).open("w", encoding="utf-8") as file:
        for r in chosen:
            name, text = str(lookup.index.rows[r][4]), lookup.index.text(r)
            about = told.get(r) or statement_of(text)
            entry = {
                "row": r,
                "name": name,
                "short": f"{name}\n{about}"[:SHORT],
                "long": (f"{told[r]}\n{text}" if r in told else text)[:LONG],
            }
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def vectors(server: str, texts: list[str]) -> Any:
    found = []
    for at in range(0, len(texts), 16):
        data = post(server, "/v1/embeddings", {"input": texts[at : at + 16]})["data"]
        found += [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
    v = np.asarray(found, dtype=np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def embed(source: str, server: str, out: str, shard: str, shards: str) -> None:
    mine = read(source)[int(shard) :: int(shards)]
    made = {f: vectors(server, [r[f] for r in mine]) for f in FIELDS}
    np.savez(out, rows=np.array([r["row"] for r in mine]), **made)
    say("embedded", len(mine), "twice")


def score(
    store: str,
    cache: str,
    repo: str,
    source: str,
    qwen: str,
    fifth: str,
    server: str,
    *queries: str,
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    corpus = read(source)
    rows = np.array([r["row"] for r in corpus])
    name = [r["name"] for r in corpus]
    parts = [np.load(p) for p in sorted(Path(qwen).rglob("*.npz"))]
    got = np.concatenate([p["rows"] for p in parts])
    at = {r: i for i, r in enumerate(got)}
    order = [at[r] for r in rows]
    arms: dict[str, Any] = {
        f"qwen {f}": np.concatenate([p[f] for p in parts])[order] for f in FIELDS
    }
    owned = [np.load(p) for p in sorted(Path(fifth).rglob("untrained-*.npz"))]
    fifth_rows = np.concatenate([p["rows"] for p in owned])
    fifth_vectors = np.concatenate([p["vectors"] for p in owned])
    where = {r: i for i, r in enumerate(fifth_rows)}
    arms["bge-small, description and text"] = fifth_vectors[[where[r] for r in rows]]
    arms["bge-small, shipped text"] = np.asarray(index.vectors[rows])
    embedder = embedder_for(lookup, cache)
    asked = [q for path in queries for q in read(path)]
    small = embedder.embed([q["query"] for q in asked], query=True)
    large = vectors(server, [ASK + q["query"] for q in asked])
    found: dict[str, dict[str, list[tuple[float, bool]]]] = defaultdict(lambda: defaultdict(list))
    for arm, matrix in arms.items():
        queried = large if arm.startswith("qwen") else small
        similar = queried @ np.asarray(matrix, dtype=np.float32).T
        for q, scores in zip(asked, similar, strict=True):
            right = {a["name"] for a in q["answers"] if a["grade"] >= 2}
            top = np.argsort(-scores, kind="stable")[:50]
            place = next((i for i, t in enumerate(top, 1) if name[t] in right), None)
            for group in (q["bucket"], "all"):
                found[group][arm].append(
                    (1 / place if place and place <= 10 else 0.0, place is not None)
                )
    for group, by_arm in sorted(found.items()):
        say(f"\n{group}:")
        for arm, values in by_arm.items():
            mrr = 100 * sum(v for v, _ in values) / len(values)
            within = 100 * sum(h for _, h in values) / len(values)
            say(f"  {arm:34} MRR@10 {mrr:5.1f}   in first 50 {within:5.1f}%   ({len(values)})")


if __name__ == "__main__":
    {"sample": sample, "embed": embed, "score": score}[sys.argv[1]](*sys.argv[2:])
