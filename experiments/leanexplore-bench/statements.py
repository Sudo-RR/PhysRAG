"""Do whole statements change what the lookup finds? (README.md, ninth round)

usage: python statements.py pins <store>
       python statements.py measure <old store> <new store> <repo root>
       python statements.py run <old store> <new store> <cache dir> <repo root> <development.jsonl> <out.jsonl> <shard> <shards>

`pins` prints the options that make `physrag dense update` read the commits a store was made from.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from bench import say
from descriptions import embedder_for, open_lookup

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.dense.index import DenseIndex
from physrag.dense.records import statement_of
from physrag.dense.store import live_index
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.engine import additive_of, answer_json
from physrag.lookup.keyword import DEPTH, keyword_indexes

ARMS = ("cut statements", "whole statements")


class Remembering:
    """The shipped reranker, which scores a text that both indexes hold only once."""

    def __init__(self, cache: str) -> None:
        self.reranker = LazyReranker(threads=None, cache_dir=Path(cache))
        self.model = self.reranker.model
        self.known: dict[tuple[str, str], float] = {}

    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        new = [text for text in dict.fromkeys(texts) if (query, text) not in self.known]
        for text, score in zip(new, self.reranker.scores(query, new), strict=True):
            self.known[query, text] = score
        return [self.known[query, text] for text in texts]


def pins(store: str) -> None:
    corpus = DenseIndex(live_index(Path(store))).manifest["corpus"]
    say(*(f"--source {c['source']} --at {c['source']}={c['commit']}" for c in corpus))


def balanced(text: str) -> bool:
    return all(text.count(a) == text.count(b) for a, b in ("()", "[]", "{}"))


def measure(old: str, new: str, repo: str) -> None:
    for arm, store in zip(ARMS, (old, new), strict=True):
        lookup = open_lookup(store, repo)
        index = lookup.index
        say(arm, index.manifest["digest"], index.manifest["extraction"])
        for library in lookup.order.libraries:
            rows = [r for low, high in lookup.spans(library.id) for r in range(low, high)]
            found = [statement_of(index.text(row)) for row in rows]
            if not rows:
                continue
            say(
                f"  {library.id}: {len(rows)} rows;",
                "brackets don't match:",
                sum(not balanced(text) for text in found),
                "; longer than the limit:",
                sum(text.endswith(" …") for text in found),
                "; empty:",
                sum(not text for text in found),
                "; median and longest:",
                sorted(map(len, found))[len(found) // 2],
                max(map(len, found)),
                "; additive:",
                sum(additive_of(index, row) is not None for row in rows),
            )


def run(
    old: str, new: str, cache: str, repo: str, queries: str, out: str, shard: str, shards: str
) -> None:
    lookups = [open_lookup(store, repo) for store in (old, new)]
    told = [load_descriptions(lookup, Path(cache) / MODELS_CACHE) for lookup in lookups]
    keywords = [keyword_indexes(lookup, d) for lookup, d in zip(lookups, told, strict=True)]
    embedder = embedder_for(lookups[0], cache)
    reranker = Remembering(cache)
    index = lookups[1].index
    spans = lookups[1].spans("mathlib")
    held = {str(index.rows[row][4]) for low, high in spans for row in range(low, high)}
    asked = [json.loads(line) for line in Path(queries).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for query in asked[int(shard) :: int(shards)]:
            reranker.known.clear()
            text, started = query["query"].strip(), time.perf_counter()
            arms: dict[str, list[str]] = {}
            for arm, lookup, d, keyword in zip(ARMS, lookups, told, keywords, strict=True):
                answer = lookup.find(
                    text,
                    mathematics=True,
                    per_library=DEPTH,
                    embed=lambda q: embedder.embed([q], query=True),
                    rerank=reranker,
                    keyword=keyword,
                    descriptions=d,
                )
                group = next(g for g in answer.groups if g.library.id == "mathlib")
                arms[arm] = [str(lookup.index.rows[hit.row][4]) for hit in group.hits]
                document = answer_json(answer, lookup.index)
            # What an agent that asks for 5 hits a library reads, with statements and without.
            for g in document["groups"]:
                g["hits"] = g["hits"][:5]
            hits = [hit for g in document["groups"] for hit in g["hits"]]
            size = len(json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode())
            for hit in hits:
                hit.pop("statement")
                hit.pop("additive_of")
            bare = len(json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode())
            row = {"id": query["id"], "mode": answer.mode, "hits": len(hits), "arms": arms}
            row |= {"bytes": size, "bytes_without": bare}
            answers = {a["name"] for a in query["answers"] if a["grade"] >= 2}
            row["held"] = not answers.isdisjoint(held)
            row["pairs"] = max(1, len(reranker.known))
            row["seconds"] = round(time.perf_counter() - started, 2)
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"pins": pins, "measure": measure, "run": run}[sys.argv[1]](*sys.argv[2:])
