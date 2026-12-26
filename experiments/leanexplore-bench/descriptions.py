"""Does a plain-English description of each Mathlib declaration help the lookup? (README.md, third and fourth rounds)

usage: python descriptions.py embed <store> <cache dir> <repo root> <corpus.jsonl> <out.npz> <shard> <shards>
       python descriptions.py words <store> <cache dir> <repo root> <corpus.jsonl> <development.jsonl> <out.jsonl> <shard> <shards>
       python descriptions.py run <store> <cache dir> <repo root> <corpus.jsonl> <vectors dir> <development.jsonl> <out.jsonl> <shard> <shards>

The descriptions are untrusted data: they are parsed as JSON, and only embedded, scored and compared.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from physrag.dense.commands import MODELS_CACHE, LazyReranker, index_model, load_embedder
from physrag.dense.index import DenseIndex
from physrag.dense.store import live_index
from physrag.lookup.engine import Lookup
from physrag.lookup.keyword import DEPTH, KeywordIndex, fuse
from physrag.lookup.order import load_order
from physrag.registry.loader import load_registry


def say(*parts: object) -> None:
    sys.stdout.write(" ".join(str(part) for part in parts) + "\n")
    sys.stdout.flush()


def open_lookup(store: str, repo: str) -> Lookup:
    root = Path(repo)
    registry = load_registry(root / "config/sources.yaml")
    index = DenseIndex(live_index(Path(store)), verify=True)
    return Lookup(index, load_order(root / "config/lookup.yaml", registry), registry.sources)


def descriptions(lookup: Lookup, corpus: str) -> tuple[list[int], dict[int, str]]:
    """Mathlib's rows, and the description of each row whose full name the corpus has."""
    known: dict[str, str] = {}
    with Path(corpus).open(encoding="utf-8") as lines:
        for line in lines:
            entry = json.loads(line)
            words = f"{entry['informal_name'] or ''}\n{entry['informal_description'] or ''}".strip()
            if words:
                known.setdefault(".".join(map(str, entry["name"])), words)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    named = {r: str(lookup.index.rows[r][4]) for r in rows}
    return rows, {r: known[name] for r, name in named.items() if name in known}


def embedder_for(lookup: Lookup, cache: str) -> Any:
    index = lookup.index
    max_tokens = int(index.manifest["parameters"]["max_tokens"])
    return load_embedder(index_model(index), Path(cache) / MODELS_CACHE, max_tokens, 1, None)


def embed(
    store: str, cache: str, repo: str, corpus: str, out: str, shard: str, shards: str
) -> None:
    lookup = open_lookup(store, repo)
    rows, described = descriptions(lookup, corpus)
    mine = sorted(described)[int(shard) :: int(shards)]
    say("Mathlib rows", len(rows), "described", len(described), "in this part", len(mine))
    embedder = embedder_for(lookup, cache)
    started = time.perf_counter()
    vectors = np.concatenate(
        [
            embedder.embed([described[r] for r in mine[at : at + 512]], query=False)
            for at in range(0, len(mine), 512)
        ]
    )
    say("embedded in", round(time.perf_counter() - started), "s")
    np.savez(out, rows=np.array(mine), vectors=vectors)


def run(
    store: str,
    cache: str,
    repo: str,
    corpus: str,
    parts: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    rows, described = descriptions(lookup, corpus)
    loaded = [np.load(path, allow_pickle=False) for path in sorted(Path(parts).rglob("*.npz"))]
    owner = np.concatenate([part["rows"] for part in loaded])
    vectors = np.concatenate([part["vectors"] for part in loaded])
    if sorted(owner.tolist()) != sorted(described):
        raise SystemExit("the vectors don't cover exactly the described rows")
    say("index", index.manifest["digest"], "Mathlib rows", len(rows), "described", len(described))
    name = {r: str(index.rows[r][4]) for r in rows}
    words = KeywordIndex((r, name[r], index.text(r)) for r in rows)
    embedder = embedder_for(lookup, cache)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    held = set(name.values())
    has_description = {name[r] for r in described}
    asked = [json.loads(line) for line in Path(queries).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for query in asked[int(shard) :: int(shards)]:
            text = query["query"].strip()
            vector = embedder.embed([text], query=True)
            answer = lookup.find(
                text, mathematics=True, per_library=DEPTH, embed=lambda _, v=vector: v
            )
            meaning = [h.row for g in answer.groups if g.library.id == "mathlib" for h in g.hits]
            pairs, seconds = 0, 0.0
            if answer.mode == "words":  # an exact name is answered as it is
                spans = lookup.spans("mathlib")
                unboosted = [hit.row for hit in index.search_spans(vector, DEPTH, spans)[0]]
                keyword = words.best(text)
                cosines = vectors @ vector[0]
                english = [int(owner[at]) for at in np.argsort(-cosines, kind="stable")[:DEPTH]]
                pools = {
                    "combined": fuse(meaning, keyword),
                    "unboosted": fuse(unboosted, keyword),
                    "described": fuse(meaning, keyword, english),
                }
                code = list(dict.fromkeys(r for pool in pools.values() for r in pool))
                started = time.perf_counter()
                of_code = dict(
                    zip(code, reranker.scores(text, [index.text(r) for r in code]), strict=True)
                )
                both = [f"{described.get(r, '')}\n{index.text(r)}" for r in pools["described"]]
                of_both = dict(zip(pools["described"], reranker.scores(text, both), strict=True))
                pairs, seconds = len(code) + len(both), time.perf_counter() - started

                def ordered(found: list[int], of: dict[int, float]) -> list[int]:
                    return sorted(found, key=of.__getitem__, reverse=True)

                arms = {
                    "combined rerank50": ordered(pools["combined"], of_code),
                    "unboosted rerank50": ordered(pools["unboosted"], of_code),
                    "descriptions alone": english,
                    "described": pools["described"],
                    "described rerank50, code read": ordered(pools["described"], of_code),
                    "described rerank50": ordered(pools["described"], of_both),
                }
            else:
                arms = dict.fromkeys(
                    (
                        "combined rerank50",
                        "unboosted rerank50",
                        "descriptions alone",
                        "described",
                        "described rerank50, code read",
                        "described rerank50",
                    ),
                    meaning,
                )
            right = {a["name"] for a in query["answers"] if a["grade"] >= 2}
            row = {
                "id": query["id"],
                "mode": answer.mode,
                "held": bool(right & held),
                "described": bool(right & has_description),
                "pairs": pairs,
                "seconds": round(seconds, 2),
                "arms": {arm: [name[r] for r in found] for arm, found in arms.items()},
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def words_only(
    store: str,
    cache: str,
    repo: str,
    corpus: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
) -> None:
    """The fourth round: descriptions searched by keyword, so none is embedded."""
    lookup = open_lookup(store, repo)
    index = lookup.index
    rows, described = descriptions(lookup, corpus)
    say("index", index.manifest["digest"], "Mathlib rows", len(rows), "described", len(described))
    name = {r: str(index.rows[r][4]) for r in rows}
    both = {
        r: f"{described[r]}\n{index.text(r)}" if r in described else index.text(r) for r in rows
    }
    code = KeywordIndex((r, name[r], index.text(r)) for r in rows)
    joined = KeywordIndex((r, name[r], both[r]) for r in rows)
    english = KeywordIndex((r, name[r], described[r]) for r in described)
    embedder = embedder_for(lookup, cache)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    asked = [json.loads(line) for line in Path(queries).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for query in asked[int(shard) :: int(shards)]:
            text = query["query"].strip()
            answer = lookup.find(
                text,
                mathematics=True,
                per_library=DEPTH,
                embed=lambda q: embedder.embed([q], query=True),
            )
            meaning = [h.row for g in answer.groups if g.library.id == "mathlib" for h in g.hits]
            pools = dict.fromkeys(
                ("read only", "one keyword index", "two keyword indexes"), meaning
            )
            of: dict[int, float] = {}
            if answer.mode == "words":
                pools = {
                    "read only": fuse(meaning, code.best(text)),
                    "one keyword index": fuse(meaning, joined.best(text)),
                    "two keyword indexes": fuse(meaning, code.best(text), english.best(text)),
                }
                pairs = list(dict.fromkeys(r for pool in pools.values() for r in pool[:20]))
                of = dict(zip(pairs, reranker.scores(text, [both[r] for r in pairs]), strict=True))
            arms = {
                arm: sorted(pool[:20], key=lambda r: of.get(r, 0.0), reverse=True) + pool[20:]
                for arm, pool in pools.items()
            }
            row = {
                "id": query["id"],
                "mode": answer.mode,
                "pairs": len(of),
                "arms": {arm: [name[r] for r in found] for arm, found in arms.items()},
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"embed": embed, "run": run, "words": words_only}[sys.argv[1]](*sys.argv[2:])
