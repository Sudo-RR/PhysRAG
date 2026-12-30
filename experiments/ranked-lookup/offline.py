"""Second-stage experiments on saved candidates, with no model run (README.md, "Offline")

usage: python offline.py <dump dir> <training dir> <trees dir> [<name>=<scores dir>]...

<dump dir> holds dump.py's output for the benchmark queries; <training dir> holds train.py's collected/, chosen/ and
scores/ for the training questions; <trees dir> the shipped trees. Each <name>=<scores dir> gives another cross-encoder's
scores for the development queries' 30 candidates (score_pairs.py). Prints strict MRR@10, overall and by kind, over the
queries the lookup answers by searching. Every model here is LightGBM on numbers already saved: it runs in minutes.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
import zlib
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import lightgbm
import numpy as np

from physrag.lookup.ranker import CHOSEN, second_signals

FOLDS = 5
SEED = 2026
TREES = {
    "objective": "lambdarank",
    "learning_rate": 0.05,
    "num_leaves": 15,
    "min_data_in_leaf": 50,
    "deterministic": True,
    "force_row_wise": True,
    "seed": SEED,
    "verbose": -1,
}
ROUNDS = 200
MADE_WEIGHT = 0.2


def read(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def collected(folder: Path) -> tuple[list[dict[str, Any]], Any, list[str]]:
    """train.py's format: questions-*.jsonl with features-*.npz beside them."""
    questions, blocks, at, columns = [], [], 0, []
    for path in sorted(folder.rglob("questions-*.jsonl")):
        part = np.load(
            path.with_name(path.name.replace("questions", "features")).with_suffix(".npz")
        )
        columns = part["columns"].tolist() or columns
        blocks.append(part["x"])
        for q in read(path):
            if q["mode"] == "words":
                q["at"] = slice(at, at := at + len(q["rows"]))
            questions.append(q)
    return questions, np.concatenate(blocks), columns


def second(columns: list[str], x: Any, chosen: list[int], first: Any, read_: Any) -> Any:
    made = second_signals({c: x[chosen, i] for i, c in enumerate(columns)}, first, list(read_))
    return np.column_stack([made[c] for c in sorted(made)])


class Groups:
    """One entry a query: its 30 chosen candidates' second-stage signals, labels and the rest."""

    def __init__(self, dump: Path, depth: int = CHOSEN) -> None:
        questions, x, self.columns = collected(dump)
        saved = {
            (r["source"], r["id"]): r for p in sorted(dump.rglob("rerank-*.jsonl")) for r in read(p)
        }
        self.items: list[dict[str, Any]] = []
        for q in questions:
            if q["mode"] != "words":
                continue
            e = saved[(q["source"], q["id"])]
            where = {row: i for i, row in enumerate(q["rows"])}
            chosen = [where[r] for r in e["reranked"][:depth]]
            first = np.asarray(e["first"])
            taken = set(chosen)
            rest = [int(i) for i in np.argsort(-first, kind="stable") if i not in taken]
            item = {"q": q, "x": x[q["at"]], "chosen": chosen, "rest": rest, "first": first}
            self.set_read(item, np.asarray(e["scores"][:depth]))
            item["label"] = np.array(
                [q["grades"].get(q["names"][i], 0) for i in chosen], dtype=float
            )
            self.items.append(item)

    def set_read(self, item: dict[str, Any], scores: Any) -> None:
        item["read"] = scores
        item["X"] = second(
            self.columns, item["x"], item["chosen"], item["first"][item["chosen"]], scores
        )

    def of(self, source: str) -> list[dict[str, Any]]:
        return [g for g in self.items if g["q"]["source"] == source]


def made_questions(train: Path, columns: list[str]) -> list[tuple[Any, Any, float]]:
    """The training questions' second-stage rows, as train.py's order step builds them."""
    questions, x, made_columns = collected(train / "collected")
    if made_columns != columns:
        raise SystemExit("the training questions' columns differ from the benchmark's")
    pools = {(p["source"], p["id"]): p for p in read(train / "chosen" / "pools.jsonl")}
    scores = {
        (r["source"], r["id"]): r
        for p in sorted((train / "scores").rglob("*.jsonl"))
        for r in read(p)
    }
    out = []
    for q in questions:
        key = (q["source"], q["id"])
        if q["mode"] != "words" or key not in pools or key not in scores:
            continue
        where = {r: i for i, r in enumerate(q["rows"])}
        chosen = [where[r] for r in pools[key]["order"][:CHOSEN]]
        rows = second(
            columns,
            x[q["at"]],
            chosen,
            np.asarray(pools[key]["scores"][:CHOSEN]),
            scores[key]["scores"],
        )
        out.append(
            (
                rows,
                np.array([q["names"][i] in q["right"] for i in chosen], dtype=float),
                MADE_WEIGHT,
            )
        )
    return out


def second_names() -> list[str]:
    """The second trees' columns, in the order `second` stacks them."""
    probe = second_signals({"kind": np.zeros(1)}, np.zeros(1), [0.0])
    return sorted(probe)


def fit(groups: Iterable[tuple[Any, Any, float]], names: list[str] | None = None) -> Any:
    usable = [(x, y, w) for x, y, w in groups if y.any() and w > 0]
    return lightgbm.train(
        TREES | {"label_gain": [0, 1, 3, 7]},
        lightgbm.Dataset(
            np.concatenate([x for x, _, _ in usable]),
            label=np.concatenate([y for _, y, _ in usable]).astype(int),
            group=[len(y) for _, y, _ in usable],
            weight=np.concatenate([np.full(len(y), w) for _, y, w in usable]),
            feature_name=names or "auto",
        ),
        num_boost_round=ROUNDS,
    )


def mrr(groups: list[dict[str, Any]], score: Callable[[dict[str, Any]], Any]) -> dict[str, float]:
    by: dict[str, list[float]] = defaultdict(list)
    for g in groups:
        q = g["q"]
        order = [g["chosen"][i] for i in np.argsort(-np.asarray(score(g)), kind="stable")] + g[
            "rest"
        ]
        right = set(q["right"])
        rr = next((1 / at for at, i in enumerate(order[:10], 1) if q["names"][i] in right), 0.0)
        by["all"].append(rr)
        by[q["kind"]].append(rr)
    return {k: round(100 * float(np.mean(v)), 1) for k, v in by.items()}


def fold(g: dict[str, Any]) -> int:
    return zlib.crc32(g["q"]["id"].encode()) % FOLDS


def rows(groups: list[dict[str, Any]]) -> list[tuple[Any, Any, float]]:
    return [(g["X"], g["label"], 1.0) for g in groups]


def crossed(dev: list[dict[str, Any]], other: list[tuple[Any, Any, float]]) -> dict[str, float]:
    """Each development query ordered by trees that never saw it: trained on the other folds
    and `other`."""
    scores: dict[int, Any] = {}
    for k in range(FOLDS):
        trees = fit(rows([g for g in dev if fold(g) != k]) + other)
        for g in dev:
            if fold(g) == k:
                scores[id(g)] = trees.predict(g["X"])
    return mrr(dev, lambda g: scores[id(g)])


def say(label: str, result: dict[str, float]) -> None:
    print(f"{label:58} {json.dumps(result)}")  # noqa: T201


def main(dump: str, train: str, trees: str, *others: str) -> None:
    groups = Groups(Path(dump))
    dev, sec = groups.of("development"), groups.of("queries")
    made = made_questions(Path(train), groups.columns)
    shipped = lightgbm.Booster(model_file=str(Path(trees) / "order.txt"))
    say("development, shipped trees", mrr(dev, lambda g: shipped.predict(g["X"])))
    say("development, cross-encoder alone", mrr(dev, lambda g: g["read"]))
    say("development, trees on benchmark-style queries, 5-fold", crossed(dev, rows(sec) + made))
    say("second set, shipped trees", mrr(sec, lambda g: shipped.predict(g["X"])))
    on_dev = fit(rows(dev) + made)
    say("second set, trees on development", mrr(sec, lambda g: on_dev.predict(g["X"])))
    for other in others:
        name, folder = other.split("=", 1)
        found = {r["id"]: r for p in sorted(Path(folder).rglob("*.jsonl")) for r in read(p)}
        kept = []
        for g in dev:
            r = found.get(g["q"]["id"])
            if r is None or r["rows"] != [g["q"]["rows"][i] for i in g["chosen"]]:
                continue
            g2 = dict(g)
            groups.set_read(g2, np.asarray(r["scores"]))
            kept.append(g2)
        seconds = sorted(r["seconds"] for r in found.values())
        say(
            f"{name}: queries, median and p95 seconds for 30",
            {
                "queries": len(kept),
                "median": round(seconds[len(seconds) // 2], 2),
                "p95": round(seconds[int(len(seconds) * 0.95)], 2),
            },
        )
        base = [g for g in dev if g["q"]["id"] in {k["q"]["id"] for k in kept}]
        say(f"{name}: shipped cross-encoder alone, same queries", mrr(base, lambda g: g["read"]))
        say(f"{name}: alone", mrr(kept, lambda g: g["read"]))
        say(f"{name}: trees, 5-fold on development only", crossed(kept, []))
        say("shipped cross-encoder: trees, 5-fold on development only", crossed(base, []))


def final(dump: str, train: str, trees: str, out: str) -> None:
    """The frozen ranked lookup's trees: the shipped first trees, and second trees trained on the
    development queries, the second set and the made questions at MADE_WEIGHT."""
    groups = Groups(Path(dump))
    names = sorted({*groups.columns, *second_names()})
    made = made_questions(Path(train), groups.columns)
    order = fit(rows(groups.of("development")) + rows(groups.of("queries")) + made, names)
    shipped = lightgbm.Booster(model_file=str(Path(trees) / "order.txt"))
    if order.feature_name() != shipped.feature_name():
        raise SystemExit("the new second trees read other columns than the shipped ones")
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    order.save_model(str(folder / "order.txt"))
    for name in ("choose.txt", "ranker.json"):
        (folder / name).write_bytes((Path(trees) / name).read_bytes())
    say("trees saved", {"folder": folder.as_posix(), "groups": len(groups.items) + len(made)})


if __name__ == "__main__":
    if sys.argv[1] == "final":
        final(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
