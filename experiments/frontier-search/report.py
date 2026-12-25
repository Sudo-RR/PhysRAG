"""Rank every arm on the shared corpus. Usage: python report.py WORK_DIR   (needs NumPy)"""

import random
import sys
from pathlib import Path

import numpy as np
from common import FORMS, load, save, say


def fuse(a: list[int], b: list[int]) -> list[int]:
    """Reciprocal rank fusion."""
    score: dict[int, float] = {}
    for hits in (a, b):
        for rank, row in enumerate(hits):
            score[row] = score.get(row, 0) + 1 / (60 + rank)
    return sorted(score, key=lambda row: -score[row])[:200]


def mean(values: list[float]) -> float:
    return sum(values) / len(values)


def within(ranks: list[int | None], depth: int) -> int:
    return sum(rank is not None and rank <= depth for rank in ranks)


def reciprocal(ranks: list[int | None]) -> list[float]:
    return [1 / rank if rank and rank <= 10 else 0.0 for rank in ranks]


def change(a: list[float], b: list[float]) -> str:
    """The paired change from b to a, with its 95% bootstrap interval."""
    rng = random.Random(1)  # noqa: S311
    d = [x - y for x, y in zip(a, b, strict=True)]
    draws = sorted(mean(rng.choices(d, k=len(d))) for _ in range(2000))
    better, worse = sum(x > 0 for x in d), sum(x < 0 for x in d)
    return f"{mean(d):+.3f} [{draws[50]:+.3f}, {draws[1949]:+.3f}], {better} better, {worse} worse"


work = Path(sys.argv[1])
rows, queries = load(work / "corpus.json"), load(work / "queries.json")
arms = load(work / "lexical.json")
names = [row[1] for row in rows]
library = {row[1]: row[0] for row in rows}
arms["embeddings"] = []
vectors = np.load(work / "vectors.npy")
for score in np.load(work / "query-vectors.npy") @ vectors.T:
    best = np.argpartition(-score, 200)[:200]
    arms["embeddings"].append(best[np.argsort(-score[best])].tolist())
arms["combined"] = [fuse(a, b) for a, b in zip(arms["text+ops"], arms["embeddings"], strict=True)]

ranks: dict[str, list[int | None]] = {}
recall: dict[str, list[float]] = {}
for arm, found in arms.items():
    for q, hits in zip(queries, found, strict=True):
        ranked = [n for n in dict.fromkeys(names[i] for i in hits) if n != q.get("self")]
        answers = q["answers"]
        if q["set"] == "docstring":
            recall.setdefault(arm, []).append(len(set(ranked[:20]) & set(answers)) / len(answers))
        else:
            rank = ranked.index(answers[0]) + 1 if answers[0] in ranked else None
            ranks.setdefault(f"{q['set']}/{arm}", []).append(rank)

targets = [q["answers"][0] for q in queries if q["set"] == "meaning"]
for form in FORMS:
    say(f"\n{form}: {len(targets)} queries, all libraries searched together")
    for arm in arms:
        got = ranks[f"{form}/{arm}"]
        by = {
            lib: within([r for r, t in zip(got, targets, strict=True) if library[t] == lib], 10)
            for lib in ("mathlib", "physlib", "frontier")
        }
        tops = " ".join(f"top{k} {within(got, k):2}" for k in (1, 5, 10, 20, 200))
        say(f"  {arm:11} {tops} MRR@10 {mean(reciprocal(got)):.3f} | top 10 by library {by}")
say("\nfound in the top 10 by at least one of the three forms")
for arm in arms:
    either = zip(*(ranks[f"{form}/{arm}"] for form in FORMS), strict=True)
    say(f"  {arm:11} {sum(within(list(three), 10) > 0 for three in either)} of {len(targets)}")
say("\ndocstring: share of the declarations used that are in the top 20")
for arm in arms:
    say(f"  {arm:11} {mean(recall[arm]):.3f}")
say("\npaired changes: MRR@10 over the hand-written queries | docstring recall")
hand = {arm: reciprocal([r for f in FORMS for r in ranks[f"{f}/{arm}"]]) for arm in arms}
for a, b in (
    ("text+ops", "text"),
    ("embeddings", "text+ops"),
    ("combined", "text+ops"),
    ("combined", "embeddings"),
):
    say(f"  {a} against {b}: {change(hand[a], hand[b])} | {change(recall[a], recall[b])}")
save(work / "ranks.json", ranks)
