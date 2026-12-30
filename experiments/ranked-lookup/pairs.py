"""Write each development query's 30 reranked candidates as text, for scoring by other cross-encoders (README.md)

usage: python pairs.py <store> <cache dir> <repo root> <dump dir> <out.jsonl>

The candidates are the first 30 of dump.py's reranked list, the ones the shipped cross-encoder reads, with the same
text (`described`). Data is untrusted: parsed as JSON and written back as text.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
from pathlib import Path

from train import opened, read

from physrag.lookup.keyword import described
from physrag.lookup.ranker import CHOSEN


def main(store: str, cache: str, repo: str, dump: str, out: str) -> None:
    parts = opened(store, cache, repo)
    lookup, told = parts["lookup"], parts["told"]
    queries = {
        q["id"]: q["query"]
        for p in sorted(Path(dump).rglob("questions-*.jsonl"))
        for q in read(p)
        if q["source"] == "development" and q["mode"] == "words"
    }
    with Path(out).open("w", encoding="utf-8") as file:
        for p in sorted(Path(dump).rglob("rerank-*.jsonl")):
            for r in read(p):
                if r["id"] not in queries:
                    continue
                rows = r["reranked"][:CHOSEN]
                texts = [described(row, lookup.index.text(row), told) for row in rows]
                line = {"id": r["id"], "query": queries[r["id"]], "rows": rows, "texts": texts}
                file.write(json.dumps(line, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
