"""Does a small learned ranker over a wider list help the lookup? (README.md, tenth round)

usage: python ranker.py collect <store> <cache dir> <repo root> <vectors dir> <out dir> <shard> <shards> <bench.jsonl> [<views.jsonl> <count> <bench.jsonl>...]
       python ranker.py choose <collected dir> <out dir> [<models dir>]
       python ranker.py rerank <store> <cache dir> <repo root> <pools.jsonl> <out.jsonl> <shard> <shards>
       python ranker.py order <collected dir> <pools.jsonl> <scores dir> <out dir> [<models dir>]

`collect` lists candidates and their features for the benchmark's queries and, if the views are given, for the training
questions. `choose` and `order` train the trees, or use those of an earlier run. Only these two need
ranker-requirements.txt. The data is untrusted: it is parsed as JSON, and only embedded, scored and compared.
"""  # noqa: E501

from __future__ import annotations

import json
import random
import sys
import time
from collections import Counter
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from bench import terms, whole
from descriptions import embedder_for, open_lookup, say
from training import HELD_OUT as SEARCH_HELD_OUT
from training import SEED, ask, usable_entries

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.dense.records import statement_of
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.engine import MAX_QUERY_CHARS, namespace_first
from physrag.lookup.keyword import DEPTH, NAME_WEIGHT, KeywordIndex, described, fuse
from physrag.lookup.quality import load_known_answers
from physrag.lookup.sets import held_out

SEARCH_PAIRS = 50_000
EACH = 100  # candidates from each of the three searches
RERANKED = 30
FOLDS = 5
MISSING = float("nan")
KINDS = ("theorem", "lemma", "def", "abbrev", "instance", "structure", "class", "inductive")
PARAMETERS = {
    "objective": "lambdarank",
    "learning_rate": 0.05,
    "num_leaves": 15,
    "min_data_in_leaf": 50,
    "lambdarank_truncation_level": RERANKED,
    "deterministic": True,
    "force_row_wise": True,
    "seed": SEED,
    "verbose": -1,
}
ROUNDS = 200


def barred_names(benches: Sequence[str]) -> set[str]:
    """Every answer, of any grade, to a query of the benchmark."""
    return {
        answer["name"]
        for bench in benches
        for line in Path(bench).read_text(encoding="utf-8").splitlines()
        for answer in json.loads(line)["answers"]
    }


def written_questions(repo: Path, order: Any, barred: set[str]) -> list[dict[str, Any]]:
    """PhysRAG's own tuning queries for Mathlib, without those that share an answer with the
    benchmark. The held-out half is not used."""
    files = [
        repo / "benchmarks/known-answers.yaml",
        *sorted((repo / "benchmarks/query-sets").glob("*.yaml")),
    ]
    return [
        {"id": known.id, "source": "written", "query": known.query, "right": list(known.answers)}
        for file in files
        for known in load_known_answers(file, order)
        if known.library == "mathlib"
        and not held_out(known.id)
        and barred.isdisjoint(known.answers)
    ]


def made_questions(
    names: set[str], views: str, count: int, benches: Sequence[str]
) -> list[dict[str, Any]]:
    entries, _, _ = usable_entries(names, views, benches)
    start = SEARCH_PAIRS + SEARCH_HELD_OUT  # those before were used in the fifth round
    made = [
        {
            "id": entry["concept_id"],
            "source": "made",
            "query": ask(entry, random.Random(f"{SEED} ranker {entry['concept_id']}")).strip(),  # noqa: S311
            "right": [entry["concept_id"]],
        }
        for entry in entries[start : start + count]
    ]
    return [question for question in made if len(question["query"]) <= MAX_QUERY_CHARS]


def bench_questions(path: str) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()]
    return [
        {
            "id": row["id"],
            "source": "bench",
            "query": row["query"].strip(),
            "right": [a["name"] for a in row["answers"] if a["grade"] >= 2],
        }
        for row in rows
    ]


def share(part: set[str], of: set[str]) -> float:
    return len(part & of) / len(of) if of else 0.0


def place(rows: Sequence[int]) -> dict[int, int]:
    return {row: at for at, row in enumerate(rows, 1)}


def collect(
    store: str,
    cache: str,
    repo: str,
    parts: str,
    out: str,
    shard: str,
    shards: str,
    bench: str,
    views: str = "",
    count: str = "0",
    *benches: str,
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    spans = lookup.spans("mathlib")
    rows = [r for low, high in spans for r in range(low, high)]
    name = {r: str(index.rows[r][4]) for r in rows}
    held = set(name.values())
    asked = bench_questions(bench)
    if views:
        written = written_questions(Path(repo), lookup.order, barred_names(benches))
        made = made_questions(held, views, int(count), benches)
        say("training questions: written", len(written), "made", len(made))
        asked += written + made
    keyword = KeywordIndex((r, name[r], described(r, index.text(r), told)) for r in rows)
    found = [np.load(p, allow_pickle=False) for p in sorted(Path(parts).rglob("untrained-*.npz"))]
    owner = np.concatenate([part["rows"] for part in found])
    order = np.argsort(owner)
    owner, vectors = owner[order], np.concatenate([part["vectors"] for part in found])[order]
    if owner.tolist() != sorted(rows):
        raise SystemExit("the vectors don't cover exactly Mathlib's rows")
    embedder = embedder_for(lookup, cache)
    about, blocks, started = [], [], time.perf_counter()
    for question in asked[int(shard) :: int(shards)]:
        query = question["query"]
        if len(query) > MAX_QUERY_CHARS:  # the lookup refuses it, so it is a miss
            about.append(
                question
                | {"mode": "refused", "held": False, "rows": [], "names": [], "shipped": []}
            )
            continue
        vector = embedder.embed([query], query=True)
        answer = lookup.find(
            query, mathematics=True, per_library=DEPTH, embed=lambda _, v=vector: v
        )
        right = set(question["right"])
        row: dict[str, Any] = {**question, "mode": answer.mode, "held": bool(right & held)}
        if answer.mode == "exact":
            hits = [h.row for g in answer.groups if g.library.id == "mathlib" for h in g.hits]
            row |= {"rows": hits, "names": [name[r] for r in hits], "shipped": hits}
            about.append(row)
            continue
        near = index.search_spans(vector, 200, spans)[0]
        meaning = [hit.row for hit in namespace_first(near, name.__getitem__, EACH)]
        wanted = " OR ".join(sorted({*terms(query), *map(whole, query.split())}))
        scored = keyword._db.execute(
            "SELECT rowid, -bm25(d, ?, 1.0) FROM d WHERE d MATCH ? "
            "ORDER BY bm25(d, ?, 1.0), rowid LIMIT 1000",
            (NAME_WEIGHT, wanted, NAME_WEIGHT),
        ).fetchall()
        words = [int(r) for r, _ in scored[:EACH]]
        cosines = vectors @ vector[0]
        text = [int(owner[at]) for at in np.argsort(-cosines, kind="stable")[:EACH]]
        shipped = fuse(meaning[:DEPTH], words[:DEPTH])
        pool = list(dict.fromkeys([*shipped, *meaning, *words, *text]))
        blocks.append(
            with_gaps(
                features(query, pool, (meaning, words, text, shipped), dict(scored), index, told)
                | {"text_cosine": cosines[np.searchsorted(owner, pool)]}
                | {"cosine": index.vectors[pool] @ vector[0]}
            )
        )
        row |= {"rows": pool, "names": [name[r] for r in pool], "shipped": shipped}
        about.append(row)
    say(len(about), "questions in", round(time.perf_counter() - started), "s")
    folder = Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    columns = sorted(blocks[0])
    np.savez(
        folder / f"features-{shard}.npz",
        columns=np.array(columns),
        x=np.concatenate([np.column_stack([b[c] for c in columns]) for b in blocks]),
    )
    with (folder / f"questions-{shard}.jsonl").open("w", encoding="utf-8") as file:
        file.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in about)


def with_gaps(block: dict[str, Any]) -> dict[str, Any]:
    """Also gives each search's score as its distance from the query's best."""
    for column in ("cosine", "text_cosine", "keyword_score"):
        block[f"{column}_gap"] = np.nanmax([*block[column], -1.0]) - np.asarray(block[column])
    return block


def features(
    query: str,
    pool: Sequence[int],
    rankings: tuple[Sequence[int], ...],
    scored: dict[int, float],
    index: Any,
    told: Any,
) -> dict[str, Any]:
    """What the trees see of each candidate: numbers only, never which declaration it is."""
    asked = set(terms(query))
    names = [str(index.rows[r][4]) for r in pool]
    inside: Counter[str] = Counter()
    for full in names:
        pieces = full.split(".")
        inside.update(".".join(pieces[:end]) for end in range(1, len(pieces)))
    columns: dict[str, list[float]] = {}

    def put(column: str, value: float) -> None:
        columns.setdefault(column, []).append(float(value))

    for label, ranking in zip(("meaning", "words", "text", "shipped"), rankings, strict=True):
        at = place(ranking)
        columns[f"{label}_rank"] = [float(at.get(r, MISSING)) for r in pool]
    for r, full in zip(pool, names, strict=True):
        statement, kind = statement_of(index.text(r)), str(index.rows[r][3])
        in_name, last = set(terms(full)), set(terms(full.rsplit(".", 1)[-1]))
        in_statement, in_told = set(terms(statement)), set(terms(told.get(r, "")))
        put("keyword_score", scored.get(r, MISSING))
        put("asked_in_name", share(in_name, asked))
        put("name_in_asked", share(asked, in_name))
        put("last_in_asked", share(asked, last))
        put("asked_in_statement", share(in_statement, asked))
        put("statement_in_asked", share(asked, in_statement))
        put("asked_in_description", share(in_told, asked) if r in told else MISSING)
        put("description_in_asked", share(asked, in_told) if r in told else MISSING)
        put("named_in_query", any(word.strip("`,.?") == full for word in query.split()))
        put("inside", inside[full])
        put("name_parts", full.count(".") + 1)
        put("statement_length", len(statement))
        put("described", r in told)
        put("kind", KINDS.index(kind) if kind in KINDS else len(KINDS))
        put("query_words", len(query.split()))
        put("query_symbols", sum(not c.isascii() or c in "=<>+*^|" for c in query) / len(query))
        put("query_goal", "⊢" in query)
        put("query_question", query.rstrip().endswith("?"))
        put("query_dotted", any("." in word.strip(".") for word in query.split()))
    return columns


def load(folder: str) -> tuple[list[dict[str, Any]], Any, list[str]]:
    """The questions searched in words, each with where its features are, and all features."""
    questions: list[dict[str, Any]] = []
    blocks, at, columns = [], 0, []
    for path in sorted(Path(folder).rglob("questions-*.jsonl")):
        part = np.load(
            path.with_name(path.name.replace("questions", "features")).with_suffix(".npz"),
            allow_pickle=False,
        )
        columns = part["columns"].tolist()
        blocks.append(part["x"])
        for line in path.read_text(encoding="utf-8").splitlines():
            question = json.loads(line)
            if question["mode"] == "words":
                question["at"] = slice(at, at := at + len(question["rows"]))
            questions.append(question)
    x = np.concatenate(blocks)
    if at != len(x):
        raise SystemExit("the features don't match the questions")
    return sorted(questions, key=lambda q: (q["source"], q["id"])), x, columns


def fit(x: Any, groups: Sequence[tuple[Any, dict[str, Any], list[str]]], columns: list[str]) -> Any:
    """Trees that put right answers first. The two sources of questions weigh the same."""
    import lightgbm

    usable = [
        (rows, question, right)
        for rows, question, names in groups
        if any(right := [n in question["right"] for n in names])
    ]
    count = Counter(question["source"] for _, question, _ in usable)
    say("trained on", dict(count))
    return lightgbm.train(
        PARAMETERS,
        lightgbm.Dataset(
            np.concatenate([x[rows] for rows, _, _ in usable]),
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


def predictions(
    x: Any, groups: list[tuple[Any, dict[str, Any], list[str]]], columns: list[str], model: Path
) -> list[Any]:
    """A score for each candidate of each group. A training question is scored by trees that
    were not trained on it. With no saved model, one is trained and saved."""
    import lightgbm

    made: dict[int, Any] = {}
    if model.exists():
        whole_model = lightgbm.Booster(model_file=str(model))
    else:
        taught = [g for g in groups if g[1]["source"] != "bench"]
        random.Random(SEED).shuffle(taught)  # noqa: S311
        for fold in range(FOLDS):
            trees = fit(x, [g for i, g in enumerate(taught) if i % FOLDS != fold], columns)
            for rows, question, _ in taught[fold::FOLDS]:
                made[id(question)] = trees.predict(x[rows])
        whole_model = fit(x, taught, columns)
        whole_model.save_model(str(model))
    gain = zip(whole_model.feature_importance("gain"), columns, strict=True)
    say("most used:", [column for _, column in sorted(gain, reverse=True)[:12]])
    return [made[id(q)] if id(q) in made else whole_model.predict(x[rows]) for rows, q, _ in groups]


def mrr(ranked: Iterator[tuple[dict[str, Any], list[str]]]) -> dict[str, float]:
    """MRR@10 by source, to see that training worked. The benchmark is scored by bench.py."""
    found: dict[str, list[float]] = {}
    for question, names in ranked:
        at = next((i for i, n in enumerate(names[:10], 1) if n in question["right"]), None)
        found.setdefault(question["source"], []).append(1 / at if at else 0.0)
    return {s: round(100 * sum(v) / len(v), 1) for s, v in found.items() if s != "bench"}


def choose(collected: str, out: str, models: str = "") -> None:
    questions, x, columns = load(collected)
    Path(out).mkdir(parents=True, exist_ok=True)
    groups = [(q["at"], q, q["names"]) for q in questions if q["mode"] == "words"]
    model = Path(models or out) / "choose.txt"
    with (Path(out) / "pools.jsonl").open("w", encoding="utf-8") as file:
        ranked = []
        for (_, q, names), scores in zip(
            groups, predictions(x, groups, columns, model), strict=True
        ):
            order = np.argsort(-scores, kind="stable")
            ranked.append((q, [names[i] for i in order]))
            pool = {
                "id": q["id"],
                "source": q["source"],
                "query": q["query"],
                "order": [q["rows"][i] for i in order],
                "scores": [float(scores[i]) for i in order],
                "shipped": q["shipped"] if q["source"] == "bench" else [],
            }
            file.write(json.dumps(pool, ensure_ascii=False) + "\n")
    say("candidates a question", round(sum(len(n) for *_, n in groups) / len(groups)))
    say("MRR@10 on training questions, held out: chosen", mrr(iter(ranked)))
    say("  the shipped fusion", mrr((q, q["names"]) for _, q, _ in groups))


def rerank(
    store: str, cache: str, repo: str, pools: str, out: str, shard: str, shards: str
) -> None:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    rows = [json.loads(line) for line in Path(pools).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for pool in rows[int(shard) :: int(shards)]:
            wanted = list(dict.fromkeys(pool["order"][:RERANKED] + pool["shipped"][:RERANKED]))
            texts = [described(r, lookup.index.text(r), told) for r in wanted]
            started = time.perf_counter()
            scores = reranker.scores(pool["query"], texts)
            row = {"id": pool["id"], "source": pool["source"], "rows": wanted, "scores": scores}
            row["seconds"] = round(time.perf_counter() - started, 2)
            file.write(json.dumps(row) + "\n")


def without_repeats(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Leaves out training questions whose ID, a declaration's name, stands for more than one."""
    count = Counter((q["source"], q["id"]) for q in questions)
    kept = [q for q in questions if count[q["source"], q["id"]] == 1]
    if any(q["source"] == "bench" and count["bench", q["id"]] > 1 for q in questions):
        raise SystemExit("a query of the benchmark is repeated")
    say("left out as repeated", len(questions) - len(kept), "of", len(questions))
    return kept


def order(collected: str, pools: str, scored: str, out: str, models: str = "") -> None:
    questions, x, columns = load(collected)
    questions = without_repeats(questions)
    Path(out).mkdir(parents=True, exist_ok=True)

    def by_question(lines: list[str]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(row["source"], row["id"]): row for row in map(json.loads, lines)}

    chosen = by_question(Path(pools).read_text(encoding="utf-8").splitlines())
    read = by_question(
        [
            line
            for path in sorted(Path(scored).rglob("scores-*.jsonl"))
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
    )
    if chosen.keys() != read.keys():
        raise SystemExit("the reranker's scores don't cover the questions")
    columns = [*columns, "chosen_rank", "chosen_score", "read_rank", "read_score", "read_gap"]
    groups, blocks, at = [], [], 0
    for q in questions:
        if q["mode"] != "words":
            continue
        key = (q["source"], q["id"])
        pool, scores = chosen[key], dict(zip(read[key]["rows"], read[key]["scores"], strict=True))
        first = pool["order"][:RERANKED]
        where = {row: i for i, row in enumerate(q["rows"])}
        q["name"] = dict(zip(q["rows"], q["names"], strict=True))
        q["read"] = sorted(first, key=lambda r, s=scores: -s[r])
        q["scores"], q["order"] = scores, pool["order"]
        rank, best = place(q["read"]), max(scores[r] for r in first)
        extra = [
            [i, pool["scores"][i - 1], rank[r], scores[r], best - scores[r]]
            for i, r in enumerate(first, 1)
        ]
        blocks.append(np.hstack([x[q["at"]][[where[r] for r in first]], np.array(extra)]))
        groups.append((slice(at, at := at + len(first)), q, [q["name"][r] for r in first]))
    model = Path(models or out) / "order.txt"
    finals = predictions(np.concatenate(blocks), groups, columns, model)
    final = {}
    for (_, q, _), scores in zip(groups, finals, strict=True):
        final[id(q)] = [q["order"][i] for i in np.argsort(-scores, kind="stable")]
    say(
        "MRR@10 on training questions, held out: trees",
        mrr((q, [q["name"][r] for r in final[id(q)]]) for _, q, _ in groups),
    )
    say(
        "  the reranker's order of the same 30",
        mrr((q, [q["name"][r] for r in q["read"]]) for _, q, _ in groups),
    )
    with (Path(out) / "run.jsonl").open("w", encoding="utf-8") as file:
        for q in questions:
            if q["source"] != "bench":
                continue
            arms = dict.fromkeys(("shipped", "chosen, reranker's order", "trees"), q["names"])
            seconds, pairs = 0.0, 0
            if q["mode"] == "words":  # an exact name is answered as it is
                scores, rest = q["scores"], q["order"][RERANKED:]
                ships = sorted(q["shipped"][:RERANKED], key=lambda r, s=scores: -s[r])
                answered = {
                    "shipped": ships + q["shipped"][RERANKED:],
                    "chosen, reranker's order": (q["read"] + rest)[:DEPTH],
                    "trees": (final[id(q)] + rest)[:DEPTH],
                }
                arms = {arm: [q["name"][r] for r in rows] for arm, rows in answered.items()}
                seconds, pairs = read["bench", q["id"]]["seconds"], len(scores)
            row = {"id": q["id"], "mode": q["mode"], "held": q["held"]}
            row |= {"pairs": pairs, "seconds": seconds, "arms": arms}
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"collect": collect, "choose": choose, "rerank": rerank, "order": order}[sys.argv[1]](
        *sys.argv[2:]
    )
