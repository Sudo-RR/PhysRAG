"""Does following the declaration graph from a few good hits surface more useful building blocks?

Usage: python hourglass.py WORK_DIR GRAPH_DIR [--final] [--exact-links] [--lean-answers]
(after lexical.py, embed.py and introduced.py)

Wide: text and embedding candidates. Narrow: the best few of both. Wide again: what those few name
in their statements (`names`), what is stated about them (`about`), and what is used together with
them (`together`). Every arm returns the same number of declarations.

A query is the docstring of a Frontier declaration. It sees only Frontier declarations that reached
main in an earlier commit, as results and as graph links. Its answers are the declarations its code
refers to that existed then, without the common vocabulary (used by more than 25 Frontier
declarations).

With `--exact-links` Frontier's links are the ones Lean recorded (exact.py), not a reading of its
source. With `--lean-answers` the answers are too.

Settings are chosen on the tuning half. `--final` also scores the held-out half: once, on the graph
of Frontier's own pins. The graph earns its place only if it beats `combined` there with a 95%
interval above zero.
"""

import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
from common import fuse, load, order, save, say

from physrag.graph.store import TYPE, load_graph

SHOWN = 20
MAX_USERS = 25
HUB = 3000
"""A declaration more others refer to than this links unrelated things: not followed inwards."""
RELATIONS = ("names", "about", "together")

type Ints = np.ndarray[Any, np.dtype[np.int64]]
type Floats = np.ndarray[Any, np.dtype[np.float64]]


class Links:
    """Edges between corpus rows, both ways, with whether the reference is in the statement."""

    def __init__(self, size: int, source: Ints, target: Ints, typed: Ints) -> None:
        self.size = size
        self.forward = self._index(source, target, typed)
        self.backward = self._index(target, source, typed)

    def _index(self, key: Ints, value: Ints, typed: Ints) -> tuple[Ints, Ints, Ints]:
        by = np.argsort(key, kind="stable")
        starts = np.concatenate(([0], np.cumsum(np.bincount(key, minlength=self.size))))
        return starts, value[by], typed[by]

    def out(self, row: int, *, statement: bool = False) -> Ints:
        return self._read(self.forward, row, statement=statement)

    def into(self, row: int, *, statement: bool = False) -> Ints:
        return self._read(self.backward, row, statement=statement)

    @staticmethod
    def _read(index: tuple[Ints, Ints, Ints], row: int, *, statement: bool) -> Ints:
        starts, values, typed = index
        span = slice(int(starts[row]), int(starts[row + 1]))
        return values[span][typed[span] > 0] if statement else values[span]


def expand(
    links: Links, seeds: list[int], allowed: np.ndarray, rarity: Floats
) -> dict[str, Floats]:
    """Each relation's score for every row, the largest scaled to 1."""
    scores = {name: np.zeros(links.size) for name in RELATIONS}
    for rank, seed in enumerate(seeds, start=1):
        named = links.out(seed, statement=True)
        scores["names"][named] += 1 / rank
        users = links.into(seed)
        if len(users) > HUB:
            continue
        users = users[allowed[users]]
        about = links.into(seed, statement=True)
        about = about[allowed[about]]
        scores["about"][about] += 1 / rank / max(len(about), 1) ** 0.5
        for user in users.tolist():
            others = links.out(user)
            scores["together"][others] += 1 / rank / len(users) / len(others)
    for score in scores.values():
        score *= rarity
        score[~allowed] = 0
        score[seeds] = 0
        score /= max(score.max(), 1e-12)
    return scores


def read_links(
    work: Path, graph_dir: Path, rows: list[Any], number: dict[str, int], *, exact: bool
) -> Links:
    """City's edges for Mathlib and Physlib, by exact name. Frontier's are the ones Lean
    recorded (exact.py) if `exact`, and read from its source if not."""
    graph = load_graph(graph_dir)
    for environment in graph.environments:
        if environment["role"] == "library":
            say("graph:", environment["source"], environment["revision"])
    row_of = np.array([number.get(name, -1) for name in graph.names], dtype=np.int64)
    counts = np.diff(graph.arrays["out_indptr"])
    source = np.repeat(row_of, counts)
    target = row_of[graph.arrays["out_indices"]]
    typed = (np.asarray(graph.arrays["out_kinds"]) & TYPE).astype(np.int64)
    is_frontier = np.array([row[0] == "frontier" for row in rows])
    keep = (source >= 0) & (target >= 0) & (source != target)
    keep &= ~is_frontier[source] & ~is_frontier[target]
    if exact:
        extra = [
            (number[name], number[u], typed)
            for name, used in load(work / "uses-exact.json").items()
            for u, typed in used.items()
        ]
    else:
        extra = [
            (number[name], number[u], int(u.rsplit(".", 1)[-1] in rows[number[name]][6]))
            for name, used in load(work / "targets.json")["uses"].items()
            if name in number
            for u in used
            if u in number
        ]
    added = np.array(extra, dtype=np.int64).T
    edges = np.concatenate((np.stack((source[keep], target[keep], typed[keep])), added), axis=1)
    # The same pair can come from two environments: one edge, typed if either is.
    pairs, inverse = np.unique(edges[0] * len(rows) + edges[1], return_inverse=True)
    either = np.zeros(len(pairs), dtype=np.int64)
    np.maximum.at(either, inverse, edges[2])
    say("links:", len(pairs), "of which from Frontier", len(extra))
    return Links(len(rows), pairs // len(rows), pairs % len(rows), either)


def interval(differences: list[float]) -> str:
    rng = random.Random(1)  # noqa: S311
    count = len(differences)
    draws = sorted(sum(rng.choices(differences, k=count)) / count for _ in range(2000))
    better, worse = sum(d > 0 for d in differences), sum(d < 0 for d in differences)
    middle = sum(differences) / count
    return f"{middle:+.3f} [{draws[50]:+.3f}, {draws[1949]:+.3f}], {better} better, {worse} worse"


def main(work: Path, graph_dir: Path, *, final: bool, exact: bool, lean: bool) -> None:
    rows, queries = load(work / "corpus.json"), load(work / "queries.json")
    text, when = load(work / "lexical.json")["text+ops"], load(work / "introduced.json")
    number: dict[str, int] = {}
    for i, row in enumerate(rows):
        number.setdefault(row[1], i)
    links = read_links(work, graph_dir, rows, number, exact=exact)
    arrived = np.array(
        [when.get(row[1], sys.maxsize) if row[0] == "frontier" else 0 for row in rows]
    )
    # How widely the libraries themselves use a declaration; Frontier's own use would leak.
    library = arrived == 0
    popular = np.array([int(library[links.into(i)].sum()) for i in range(len(rows))])
    uses = load(work / "uses-exact.json") if lean else load(work / "targets.json")["uses"]
    users = Counter(u for used in uses.values() for u in used)
    vectors, asked = np.load(work / "vectors.npy"), np.load(work / "query-vectors.npy")

    found: dict[str, dict[str, float]] = {}
    sizes: dict[str, list[int]] = {}
    halves: dict[str, list[str]] = {"tuning": [], "held out": []}
    for q, hits, vector in zip(queries, text, asked, strict=True):
        if q["set"] != "docstring" or q["self"] not in when:
            continue
        half = "held out" if int(order("hourglass-v1", q["self"])[:2], 16) % 2 else "tuning"
        now = when[q["self"]]
        allowed = arrived < now
        answers = {
            number[a]
            for a in (uses.get(q["self"], ()) if lean else q["answers"])
            if allowed[number[a]] and users[a] <= MAX_USERS
        }
        if not answers:
            continue
        halves[half].append(q["self"])
        if half == "held out" and not final:
            continue
        similarity = np.where(allowed, vectors @ vector, -1.0)
        best = np.argpartition(-similarity, 200)[:200]
        dense = best[np.argsort(-similarity[best])].tolist()
        lexical = [row for row in hits if allowed[row]]
        combined = fuse(lexical, dense)
        arms = {"text": lexical, "embeddings": dense, "combined": combined}
        for strength in (0.0, 0.5):
            rarity = 1 / (1 + popular) ** strength
            for seeds in (5, 10):
                scores = expand(links, combined[:seeds], allowed, rarity)
                scores["all"] = np.sum([scores[name] for name in RELATIONS], axis=0)
                for relation, score in scores.items():
                    top = np.argsort(-score, kind="stable")[:200]
                    reached = [int(row) for row in top if score[row] > 0]
                    label = f"{relation}, {seeds} seeds, rarity {strength}"
                    arms[label] = [*combined[:seeds], *reached, *combined[seeds:]]
                    arms[f"{label}, fused"] = fuse(combined, reached)
        common = np.argsort(-np.where(allowed, popular, -1), kind="stable")[:SHOWN].tolist()
        arms["control: 5 seeds, then the most used"] = [*combined[:5], *common]
        for arm, ranked in arms.items():
            shown = list(dict.fromkeys(ranked))[:SHOWN]
            if not all(allowed[row] for row in shown):
                raise RuntimeError(f"{arm} showed {q['self']} something from its future")
            found.setdefault(arm, {})[q["self"]] = len(answers & set(shown)) / len(answers)
            sizes.setdefault(arm, []).append(
                sum(len(f"{rows[i][1]} : {rows[i][6][:300]}\n") for i in shown)
            )

    def mean(arm: str, names: list[str]) -> float:
        return sum(found[arm][name] for name in names) / len(names)

    tuning = halves["tuning"]
    say(f"queries: {len(tuning)} tuning, {len(halves['held out'])} held out")
    say(f"share of the building blocks among {SHOWN} shown, tuning half:")
    for arm in sorted(found, key=lambda arm: -mean(arm, tuning)):
        characters = sorted(sizes[arm])[len(sizes[arm]) // 2]
        say(f"  {mean(arm, tuning):.3f}  {arm} ({characters} characters)")
    chosen = max((arm for arm in found if "seeds, rarity" in arm), key=lambda a: mean(a, tuning))
    report = {"chosen": chosen, "found": found}
    for half in ("tuning", "held out") if final else ("tuning",):
        names = halves[half]
        say(f"{half}: `{chosen}` {mean(chosen, names):.3f}")
        for arm in ("combined", "text", "control: 5 seeds, then the most used"):
            change = [found[chosen][name] - found[arm][name] for name in names]
            say(f"  against {arm} ({mean(arm, names):.3f}): {interval(change)}")
    name = "hourglass-final" if final else f"hourglass{'-exact' * exact}{'-lean' * lean}"
    save(work / f"{name}.json", report)


if __name__ == "__main__":
    options = sys.argv[3:]
    main(
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        final="--final" in options,
        exact="--exact-links" in options,
        lean="--lean-answers" in options,
    )
