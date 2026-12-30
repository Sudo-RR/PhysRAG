"""Step 4: descriptions written by a free model. A fast test through the reranker (README.md)

usage: python describe.py plan <store> <cache dir> <repo root> <fresh.jsonl> <shipped.jsonl> <swap> <out dir>
       python describe.py write <tasks.jsonl> <server> <out.jsonl> <shard> <shards>
       python describe.py score <store> <cache dir> <repo root> <plan dir> <written dir> <out.jsonl> <shard> <shards>
       python describe.py report <scored dir>

Two questions, each on `--combined`'s own 30 reranked candidates for the new queries:
- fill: for the queries whose answer has no description, does writing one for every candidate that lacks one help?
- swap: for `swap` other queries, does the reranker order as well when every description is the free model's?
Texts are untrusted: they are only sent to models on this machine, and the replies are only read as text.
"""  # noqa: E501

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

from probe import DESCRIBE, LONGEST, post, read

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "leanexplore-bench"))

from descriptions import open_lookup, say

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.lookup.descriptions import load_descriptions

RERANKED = 30
DRAWS = 10_000


def plan(store: str, cache: str, repo: str, fresh: str, shipped: str, swap: str, out: str) -> None:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    row_of = {str(lookup.index.rows[r][4]): r for r in rows}
    found = {r["id"]: r["arms"]["shipped"] for r in read(shipped)}
    fill, described = [], []
    for q in read(fresh):
        answer = q["answers"][0]["name"]
        names = found[q["id"]]
        if answer not in row_of or len(names) < 2 or any(n not in row_of for n in names):
            continue
        entry = {"id": q["id"], "query": q["query"], "answer": answer, "names": names}
        (described if row_of[answer] in told else fill).append(entry)
    swapped = random.Random(4).sample(described, int(swap))  # noqa: S311
    wanted = {row_of[n] for q in fill for n in q["names"][:RERANKED] if row_of[n] not in told}
    wanted |= {row_of[n] for q in swapped for n in q["names"][:RERANKED]}
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan.json").write_text(json.dumps({"fill": fill, "swap": swapped}), encoding="utf-8")
    with (folder / "tasks.jsonl").open("w", encoding="utf-8") as file:
        for r in sorted(wanted):
            task = {
                "row": r,
                "name": str(lookup.index.rows[r][4]),
                "text": lookup.index.text(r)[:LONGEST],
            }
            file.write(json.dumps(task, ensure_ascii=False) + "\n")
    say("fill", len(fill), "queries; swap", len(swapped), "; descriptions to write", len(wanted))


def write(tasks: str, server: str, out: str, shard: str, shards: str) -> None:
    with Path(out).open("w", encoding="utf-8") as file:
        for task in read(tasks)[int(shard) :: int(shards)]:
            reply = post(
                server,
                "/v1/chat/completions",
                {
                    "messages": [
                        {"role": "system", "content": DESCRIBE},
                        {"role": "user", "content": task["text"]},
                    ],
                    "temperature": 0,
                    "max_tokens": 1500,
                    "chat_template_kwargs": {"enable_thinking": False, "reasoning_effort": "low"},
                },
            )
            text = " ".join(str(reply["choices"][0]["message"].get("content") or "").split())
            file.write(json.dumps({"row": task["row"], "description": text[:600]}) + "\n")
            file.flush()


def score(
    store: str, cache: str, repo: str, planned: str, written: str, out: str, shard: str, shards: str
) -> None:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    row_of = {str(lookup.index.rows[r][4]): r for r in rows}
    free = {
        d["row"]: d["description"] for p in Path(written).rglob("*.jsonl") for d in read(str(p))
    }
    mine = json.loads(Path(planned, "plan.json").read_text(encoding="utf-8"))
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))

    def text(r: int, description: str | None) -> str:
        body = lookup.index.text(r)
        return f"{description}\n{body}" if description else body

    jobs = [("fill", q) for q in mine["fill"]] + [("swap", q) for q in mine["swap"]]
    with Path(out).open("w", encoding="utf-8") as file:
        for test, q in jobs[int(shard) :: int(shards)]:
            first = [row_of[n] for n in q["names"][:RERANKED]]
            before = [text(r, told.get(r)) for r in first]
            if test == "fill":
                after = [text(r, told.get(r) or free.get(r)) for r in first]
            else:
                after = [text(r, free.get(r)) for r in first]
            ranked = {}
            for arm, texts in (("before", before), ("after", after)):
                scores = reranker.scores(q["query"], texts)
                order = sorted(range(len(first)), key=lambda i, s=scores: -s[i])
                ranked[arm] = [q["names"][i] for i in order] + q["names"][RERANKED:]
            row = {"test": test, "id": q["id"], "answer": q["answer"], **ranked}
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def report(scored: str) -> None:
    rows = [r for p in sorted(Path(scored).rglob("*.jsonl")) for r in read(str(p))]
    by: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for r in rows:

        def rr(names: list[str], answer: str = r["answer"]) -> float:
            at = next((i for i, n in enumerate(names[:10], 1) if n == answer), None)
            return 1 / at if at else 0.0

        by[r["test"]].append((rr(r["before"]), rr(r["after"])))
    rng = random.Random(1)  # noqa: S311
    for test, pairs in sorted(by.items()):
        gaps = [b - a for a, b in pairs]
        draws = sorted(sum(rng.choices(gaps, k=len(gaps))) / len(gaps) for _ in range(DRAWS))
        before = 100 * sum(a for a, _ in pairs) / len(pairs)
        after = 100 * sum(b for _, b in pairs) / len(pairs)
        low, high = 100 * draws[DRAWS // 40], 100 * draws[-DRAWS // 40 - 1]
        say(
            f"{test}: {len(pairs)} queries; MRR@10 {before:.1f} with LeanSearch's descriptions, "
            f"{after:.1f} with the free model's; difference {after - before:+.1f} "
            f"({low:+.1f} to {high:+.1f})"
        )


if __name__ == "__main__":
    {"plan": plan, "write": write, "score": score, "report": report}[sys.argv[1]](*sys.argv[2:])
