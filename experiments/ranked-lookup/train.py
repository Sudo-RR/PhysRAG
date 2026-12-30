"""Train and score the ranked lookup on a real index (README.md)

usage: python train.py collect <store> <cache dir> <repo root> <out dir> <shard> <shards> <views.jsonl> <count> <barred.jsonl>...
       python train.py choose <collected dir> <out dir>
       python train.py rerank <store> <cache dir> <repo root> <pools.jsonl> <out.jsonl> <shard> <shards>
       python train.py order <collected dir> <pools.jsonl> <scores dir> <out dir>
       python train.py run <store> <cache dir> <repo root> <ranker dir> <bench.jsonl> <out.jsonl> <shard> <shards>

`collect` reads each question's candidates and signals through the lookup itself (physrag.lookup.engine and .ranker), so the
trees are trained on what the lookup computes when it serves. `run` answers the benchmark's queries with `--combined` and with
the trained trees, through the same code a user runs. The data is untrusted: it is parsed as JSON, and its strings are only
embedded, scored and compared.
"""  # noqa: E501

from __future__ import annotations

import json
import os
import random
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "leanexplore-bench"))

from descriptions import embedder_for, open_lookup, say
from ranker import (
    FOLDS,
    PARAMETERS,
    ROUNDS,
    SEED,
    barred_names,
    bench_questions,
    made_questions,
    written_questions,
)

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.engine import MAX_QUERY_CHARS
from physrag.lookup.keyword import DEPTH, described, keyword_indexes
from physrag.lookup.ranker import CHOSEN, FORMAT, ranked_inputs, second_signals, signals

LIBRARY = os.environ.get("LIBRARY", "mathlib")


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def opened(store: str, cache: str, repo: str) -> dict[str, Any]:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    library = next(lib for lib in lookup.order.libraries if lib.id == LIBRARY)
    return {
        "lookup": lookup,
        "told": told,
        "library": library,
        "keyword": keyword_indexes(lookup, told),
        "embedder": embedder_for(lookup, cache),
    }


def collect(
    store: str,
    cache: str,
    repo: str,
    out: str,
    shard: str,
    shards: str,
    views: str,
    count: str,
    *barred: str,
) -> None:
    """The training questions' candidates and signals. A question that shares an answer with a
    barred query, of the benchmark or the new queries, is left out."""
    parts = opened(store, cache, repo)
    lookup, told = parts["lookup"], parts["told"]
    wide = ranked_inputs(lookup.index, None, Path(cache), None)
    held = {
        str(lookup.index.rows[r][4])
        for low, high in lookup.spans(LIBRARY)
        for r in range(low, high)
    }
    banned = barred_names(barred)
    written = written_questions(Path(repo), lookup.order, banned)
    made = made_questions(held, views, int(count), list(barred))
    made = [q for q in made if banned.isdisjoint(q["right"])]
    # EXTRA_QUESTIONS: benchmark-format files to train on as well, separated by ":"
    extra = [
        q
        for path in filter(None, os.environ.get("EXTRA_QUESTIONS", "").split(":"))
        for q in bench_questions(path)
        if q["right"] and banned.isdisjoint(q["right"])
    ]
    say("training questions: written", len(written), "made", len(made), "extra", len(extra))
    asked = written + made + extra
    about, blocks, columns, started = [], [], None, time.perf_counter()
    for question in asked[int(shard) :: int(shards)]:
        query = question["query"].strip()
        right = set(question["right"])
        row: dict[str, Any] = {**question, "held": bool(right & held)}
        if len(query) > MAX_QUERY_CHARS or lookup.exact(query):
            about.append(row | {"mode": "skipped", "rows": [], "names": []})
            continue
        vector = parts["embedder"].embed([query], query=True)
        large = None if wide["large"] is None else wide["large"](query)
        found = lookup.searches(query, parts["library"], vector, large, parts["keyword"][LIBRARY])
        pool = found.pool()
        candidates = lookup.candidates(pool, told, wide["uses"])
        block = signals(query, found, candidates)
        columns = columns or sorted(block)
        blocks.append(np.column_stack([block[c] for c in columns]))
        about.append(row | {"mode": "words", "rows": pool, "names": [c.name for c in candidates]})
    say(len(about), "questions in", round(time.perf_counter() - started), "s")
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    np.savez(
        folder / f"features-{shard}.npz", columns=np.array(columns or []), x=np.concatenate(blocks)
    )
    with (folder / f"questions-{shard}.jsonl").open("w", encoding="utf-8") as file:
        file.writelines(json.dumps(q, ensure_ascii=False) + "\n" for q in about)


def load(folder: str) -> tuple[list[dict[str, Any]], Any, list[str]]:
    questions, blocks, at, columns = [], [], 0, []
    for path in sorted(Path(folder).rglob("questions-*.jsonl")):
        part = np.load(
            path.with_name(path.name.replace("questions", "features")).with_suffix(".npz")
        )
        columns = part["columns"].tolist() or columns
        blocks.append(part["x"])
        for question in read(path):
            if question["mode"] == "words":
                question["at"] = slice(at, at := at + len(question["rows"]))
            questions.append(question)
    x = np.concatenate(blocks)
    if at != len(x):
        raise SystemExit("the features don't match the questions")
    count = Counter((q["source"], q["id"]) for q in questions)
    kept = [q for q in questions if count[q["source"], q["id"]] == 1]
    say("left out as repeated", len(questions) - len(kept))
    return sorted(kept, key=lambda q: (q["source"], q["id"])), x, columns


def fit(x: Any, groups: list[tuple[Any, dict[str, Any], list[str]]], columns: list[str]) -> Any:
    import lightgbm

    usable = [
        (r, q, right) for r, q, names in groups if any(right := [n in q["right"] for n in names])
    ]
    count = Counter(q["source"] for _, q, _ in usable)
    say("trained on", dict(count))
    return lightgbm.train(
        PARAMETERS | {"lambdarank_truncation_level": CHOSEN},
        lightgbm.Dataset(
            np.concatenate([x[r] for r, _, _ in usable]),
            label=np.concatenate([right for *_, right in usable]).astype(int),
            group=[len(right) for *_, right in usable],
            weight=np.concatenate(
                [np.full(len(r), len(usable) / count[q["source"]]) for _, q, r in usable]
            ),
            feature_name=columns,
            categorical_feature=["kind"],
        ),
        num_boost_round=ROUNDS,
    )


def scored(
    x: Any, groups: list[tuple[Any, dict[str, Any], list[str]]], columns: list[str]
) -> tuple[list[Any], Any]:
    """Each group's scores: a training question's from trees not trained on it. And the trees
    trained on every training question."""
    taught = [g for g in groups if g[1]["source"] != "bench"]
    random.Random(SEED).shuffle(taught)  # noqa: S311
    made: dict[int, Any] = {}
    for fold in range(FOLDS):
        trees = fit(x, [g for i, g in enumerate(taught) if i % FOLDS != fold], columns)
        for rows, question, _ in taught[fold::FOLDS]:
            made[id(question)] = trees.predict(x[rows])
    whole = fit(x, taught, columns)
    gain = sorted(zip(whole.feature_importance("gain"), columns, strict=True), reverse=True)
    say("most used:", [c for _, c in gain[:14]])
    return [made[id(q)] if id(q) in made else whole.predict(x[r]) for r, q, _ in groups], whole


def choose(collected: str, out: str) -> None:
    questions, x, columns = load(collected)
    groups = [(q["at"], q, q["names"]) for q in questions if q["mode"] == "words"]
    scores, whole = scored(x, groups, columns)
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    whole.save_model(str(folder / "choose.txt"))
    with (folder / "pools.jsonl").open("w", encoding="utf-8") as file:
        for (_, q, _), s in zip(groups, scores, strict=True):
            order = np.argsort(-s, kind="stable")
            pool = {
                "id": q["id"],
                "source": q["source"],
                "query": q["query"],
                "order": [q["rows"][i] for i in order],
                "scores": [float(s[i]) for i in order],
            }
            file.write(json.dumps(pool, ensure_ascii=False) + "\n")


def rerank(
    store: str, cache: str, repo: str, pools: str, out: str, shard: str, shards: str
) -> None:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    with Path(out).open("w", encoding="utf-8") as file:
        for pool in read(Path(pools))[int(shard) :: int(shards)]:
            rows = pool["order"][:CHOSEN]
            texts = [described(r, lookup.index.text(r), told) for r in rows]
            row = {
                "id": pool["id"],
                "source": pool["source"],
                "rows": rows,
                "scores": reranker.scores(pool["query"], texts),
            }
            file.write(json.dumps(row) + "\n")


def order(collected: str, pools: str, scores: str, out: str) -> None:
    questions, x, columns = load(collected)
    chosen = {(p["source"], p["id"]): p for p in read(Path(pools))}
    read_scores = {
        (r["source"], r["id"]): r for p in sorted(Path(scores).rglob("*.jsonl")) for r in read(p)
    }
    blocks, groups, at, second_columns = [], [], 0, []
    for q in questions:
        key = (q["source"], q["id"])
        if q["mode"] != "words" or key not in chosen or key not in read_scores:
            continue
        pool, found = chosen[key], read_scores[key]
        where = {row: i for i, row in enumerate(q["rows"])}
        picked = [where[r] for r in pool["order"][:CHOSEN]]
        first = {c: x[q["at"]][picked, i] for i, c in enumerate(columns)}
        made = second_signals(first, np.asarray(pool["scores"][:CHOSEN]), found["scores"])
        second_columns = sorted(made)
        blocks.append(np.column_stack([made[c] for c in second_columns]))
        names = [q["names"][i] for i in picked]
        groups.append((slice(at, at := at + len(picked)), q, names))
    data = np.concatenate(blocks)
    trees = fit(data, [g for g in groups if g[1]["source"] != "bench"], second_columns)
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    trees.save_model(str(folder / "order.txt"))
    choose_file = Path(pools).with_name("choose.txt")
    (folder / "choose.txt").write_text(choose_file.read_text(encoding="utf-8"), encoding="utf-8")
    (folder / "ranker.json").write_text(
        json.dumps({"format": FORMAT, "id": f"ranked-{time.strftime('%Y%m%d')}"}), encoding="utf-8"
    )
    say("trees saved:", sorted(p.name for p in folder.iterdir()))


def run(
    store: str, cache: str, repo: str, trees: str, bench: str, out: str, shard: str, shards: str
) -> None:
    parts = opened(store, cache, repo)
    lookup, told = parts["lookup"], parts["told"]
    inputs = ranked_inputs(lookup.index, Path(trees), Path(cache), None)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    held = {
        str(lookup.index.rows[r][4])
        for low, high in lookup.spans(LIBRARY)
        for r in range(low, high)
    }
    with Path(out).open("w", encoding="utf-8") as file:
        for q in read(Path(bench))[int(shard) :: int(shards)]:
            query, arms = q["query"].strip(), {}
            for arm, extra in (("combined", {}), ("ranked", inputs)):
                names: list[str] = []
                mode = "refused"
                if len(query) <= MAX_QUERY_CHARS:
                    answer = lookup.find(
                        query,
                        mathematics=True,
                        per_library=DEPTH,
                        embed=lambda t: parts["embedder"].embed([t], query=True),
                        rerank=reranker,
                        keyword=parts["keyword"],
                        descriptions=told,
                        **extra,
                    )
                    mode = answer.mode
                    group = next(g for g in answer.groups if g.library.id == LIBRARY)
                    names = [str(lookup.index.rows[h.row][4]) for h in group.hits]
                arms[arm] = names
            right = {a["name"] for a in q["answers"] if a["grade"] >= 2}
            row = {
                "id": q["id"],
                "mode": mode,
                "held": bool(right & held),
                "pairs": 1,
                "seconds": 0,
                "arms": arms,
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    commands = {"collect": collect, "choose": choose, "rerank": rerank, "order": order, "run": run}
    commands[sys.argv[1]](*sys.argv[2:])
