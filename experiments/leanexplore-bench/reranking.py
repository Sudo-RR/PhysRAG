"""Does training the reranker on Lean queries help the lookup? (README.md, sixth round)
And does reranking more than 20 help? (seventh round: depths, with the shipped reranker)

usage: python reranking.py mine <store> <cache dir> <repo root> <views.jsonl> <search.onnx> <vectors dir> <count> <out.jsonl> <shard> <shards> <bench.jsonl>...
       python reranking.py train <groups dir> <weights dir> <out.onnx> <minutes>
       python reranking.py score <store> <cache dir> <repo root> <reranker.onnx> <run5.jsonl> <development.jsonl> <out.jsonl> <shard> <shards>
       python reranking.py depths <store> <cache dir> <repo root> <run5.jsonl> <development.jsonl> <out.jsonl> <shard> <shards>

Only `train` needs training-requirements.txt. The data is untrusted, as in training.py.
"""  # noqa: E501

from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from descriptions import open_lookup, say
from tokenizers import Tokenizer
from training import HELD_OUT as SEARCH_HELD_OUT
from training import RERANKED, SEED, ask, embedder, usable_entries

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.dense.embed import cpu_session
from physrag.dense.models import RERANK_MODEL, RERANKERS, local_path, read_verified
from physrag.dense.rerank import Reranker
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.keyword import DEPTH, KeywordIndex, described, fuse

MODEL = RERANKERS[RERANK_MODEL]
SEARCH_PAIRS = 50_000
WRONG = 5
TOKENS = 256
TRAINED_LAYERS = 8
STEP = 8
RATE, WARMUP, SMOOTHING = 2e-5, 0.1, 0.1
HELD_OUT = 200
DEPTHS = (20, 30, 40, 50)


def mine(
    store: str,
    cache: str,
    repo: str,
    views: str,
    model: str,
    parts: str,
    count: str,
    out: str,
    shard: str,
    shards: str,
    *benches: str,
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    name = {r: str(index.rows[r][4]) for r in rows}
    row_of = {name[r]: r for r in rows}
    entries, _, _ = usable_entries(set(row_of), views, benches)
    start = SEARCH_PAIRS + SEARCH_HELD_OUT  # those before trained or tested the search model
    chosen = entries[start : start + int(count)]
    if len(chosen) < int(count):
        raise SystemExit("too few entries are left")
    keyword = KeywordIndex((r, name[r], described(r, index.text(r), told)) for r in rows)
    found = [np.load(p, allow_pickle=False) for p in sorted(Path(parts).rglob("trained-*.npz"))]
    owner = np.concatenate([part["rows"] for part in found])
    vectors = np.concatenate([part["vectors"] for part in found])
    if sorted(owner.tolist()) != sorted(rows):
        raise SystemExit("the vectors don't cover exactly Mathlib's rows")
    using = embedder(cache, model, 512)
    inside, started = 0, time.perf_counter()
    mine = chosen[int(shard) :: int(shards)]
    with Path(out).open("w", encoding="utf-8") as file:
        for entry in mine:
            draw = random.Random(f"{SEED} {entry['concept_id']}")  # noqa: S311
            query = ask(entry, draw).strip()
            cosines = vectors @ using.embed([query], query=True)[0]
            best = [int(owner[at]) for at in np.argsort(-cosines, kind="stable")[:DEPTH]]
            pool = fuse(best, keyword.best(query))[:RERANKED]
            right = entry["concept_id"]
            inside += any(name[r] == right for r in pool)
            wrong = draw.sample([r for r in pool if name[r] != right], WRONG)
            descriptions = told if draw.random() < 0.7 else {}
            texts = [described(r, index.text(r), descriptions) for r in (row_of[right], *wrong)]
            file.write(json.dumps({"query": query, "texts": texts}, ensure_ascii=False) + "\n")
    say(
        len(mine), "groups in", round(time.perf_counter() - started), "s; answer in the 20:", inside
    )


def train(source: str, weights: str, out: str, minutes: str) -> None:
    import torch
    from transformers import AutoModelForSequenceClassification

    torch.manual_seed(SEED)
    groups = [
        json.loads(line)
        for path in sorted(Path(source).rglob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    random.Random(SEED).shuffle(groups)  # noqa: S311
    held, groups = groups[:HELD_OUT], groups[HELD_OUT:]
    model = AutoModelForSequenceClassification.from_pretrained(
        weights,
        local_files_only=True,
        use_safetensors=True,
        attn_implementation="sdpa",
        reference_compile=False,
    )
    model.requires_grad_(False)
    for part in (*model.model.layers[-TRAINED_LAYERS:], model.model.final_norm):
        part.requires_grad_(True)
    model.head.requires_grad_(True)
    model.classifier.requires_grad_(True)
    tokenizer_bytes = (Path(weights) / "tokenizer.json").read_bytes()
    tokenizer = Tokenizer.from_str(tokenizer_bytes.decode())
    tokenizer.enable_padding(pad_id=model.config.pad_token_id, pad_token="[PAD]")  # noqa: S106
    tokenizer.enable_truncation(TOKENS, strategy="longest_first")

    def scores(group: dict[str, Any]) -> Any:
        found = tokenizer.encode_batch([(group["query"], text) for text in group["texts"]])
        ids = torch.tensor([e.ids for e in found])
        mask = torch.tensor([e.attention_mask for e in found])
        return model(input_ids=ids, attention_mask=mask).logits[:, 0]

    def check(when: str) -> None:
        """MRR on groups never trained on: the place of the right text among the six."""
        model.eval()
        with torch.no_grad():
            places = [int((s[1:] >= s[0]).sum()) + 1 for s in map(scores, held)]
        first = sum(p == 1 for p in places) / len(places)
        score = sum(1 / p for p in places) / len(places)
        say(when, "held-out MRR", round(100 * score, 1), "first", round(100 * first, 1))
        model.train()

    check("before:")
    steps = len(groups) // STEP
    trained = [p for p in model.parameters() if p.requires_grad]
    say("groups", len(groups), "parameters trained", sum(p.numel() for p in trained))
    optimiser = torch.optim.AdamW(trained, lr=RATE, weight_decay=0.01)
    warm = max(1, round(WARMUP * steps))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimiser, lambda n: min((n + 1) / warm, max(0.0, (steps - n) / max(1, steps - warm)))
    )
    started, losses = time.perf_counter(), []
    for step in range(1, steps + 1):
        optimiser.zero_grad()
        for group in groups[(step - 1) * STEP : step * STEP]:
            loss = torch.nn.functional.cross_entropy(
                scores(group)[None], torch.tensor([0]), label_smoothing=SMOOTHING
            )
            (loss / STEP).backward()
            losses.append(loss.item())
            if not math.isfinite(losses[-1]):
                raise SystemExit("the loss is not finite")
        torch.nn.utils.clip_grad_norm_(trained, 1.0)
        optimiser.step()
        schedule.step()
        elapsed = time.perf_counter() - started
        if step % 20 == 0 or step in (2, steps):
            recent = losses[-20 * STEP :]
            mean = sum(recent) / len(recent)
            say(f"step {step}/{steps} loss {mean:.3f} groups/s {step * STEP / elapsed:.3f}")
        if elapsed > 60 * float(minutes):
            say("STOPPED EARLY at the time limit, step", step, "of", steps)
            break
    check("after:")

    class Logits(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.inner = model

        def forward(self, ids: Any, mask: Any) -> Any:
            return self.inner(input_ids=ids, attention_mask=mask).logits

    model.eval()
    sample = torch.full((2, 8), 100)
    axes = {0: "batch", 1: "length"}
    torch.onnx.export(
        Logits(),
        (sample, torch.ones_like(sample)),
        out,
        input_names=["input_ids", "attention_mask"],
        output_names=["logits"],
        dynamic_axes={"input_ids": axes, "attention_mask": axes, "logits": {0: "batch"}},
        opset_version=17,
        dynamo=False,
    )
    exported = Reranker(
        MODEL,
        Tokenizer.from_str(tokenizer_bytes.decode()),
        cpu_session(Path(out).read_bytes(), None),
    )
    tokenizer.enable_truncation(MODEL.max_tokens, strategy="longest_first")
    worst = 0.0
    with torch.no_grad():
        for group in held[:3]:
            got = np.array(exported.scores(group["query"], group["texts"]))
            worst = max(worst, float(np.abs(got - scores(group).numpy()).max()))
    say("largest difference between the exported and the trained model", worst)
    if worst > 1e-2:
        raise SystemExit("the exported model differs from the trained one")


def score(
    store: str,
    cache: str,
    repo: str,
    model: str,
    before: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    models = Path(cache) / MODELS_CACHE
    told = load_descriptions(lookup, models)
    row_of: dict[str, int] = {}
    for low, high in lookup.spans("mathlib"):
        for r in range(low, high):
            row_of.setdefault(str(index.rows[r][4]), r)
    tokenizer = read_verified(local_path(models, MODEL, MODEL.tokenizer), MODEL.tokenizer)
    session = cpu_session(Path(model).read_bytes(), None)
    reranker = Reranker(MODEL, Tokenizer.from_str(tokenizer.decode()), session)
    asked = {
        q["id"]: q["query"].strip()
        for q in map(json.loads, Path(queries).read_text(encoding="utf-8").splitlines())
    }
    earlier = [json.loads(line) for line in Path(before).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for row in earlier[int(shard) :: int(shards)]:
            pools = {arm: row["arms"][arm] for arm in ("shipped", "trained")}
            of: dict[str, float] = {}
            started = time.perf_counter()
            if row["mode"] == "words":  # an exact name is answered as it is
                names = list(dict.fromkeys(n for pool in pools.values() for n in pool[:RERANKED]))
                texts = [described(row_of[n], index.text(row_of[n]), told) for n in names]
                of = dict(zip(names, reranker.scores(asked[row["id"]], texts), strict=True))
            arms = {
                f"{arm}, new reranker": sorted(
                    pool[:RERANKED], key=lambda n: of.get(n, 0.0), reverse=True
                )
                + pool[RERANKED:]
                for arm, pool in pools.items()
            }
            row |= {"pairs": len(of), "seconds": round(time.perf_counter() - started, 2)}
            row["arms"] = arms
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def depths(
    store: str,
    cache: str,
    repo: str,
    before: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
) -> None:
    """Only the order of the first 20 was changed in run5.jsonl, so its first k are the fused k."""
    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    row_of: dict[str, int] = {}
    for low, high in lookup.spans("mathlib"):
        for r in range(low, high):
            row_of.setdefault(str(index.rows[r][4]), r)
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    asked = {
        q["id"]: q["query"].strip()
        for q in map(json.loads, Path(queries).read_text(encoding="utf-8").splitlines())
    }
    earlier = [json.loads(line) for line in Path(before).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for row in earlier[int(shard) :: int(shards)]:
            pools = {arm: row["arms"][arm] for arm in ("shipped", "trained")}
            of: dict[str, float] = {}
            started = time.perf_counter()
            if row["mode"] == "words":  # an exact name is answered as it is
                names = list(dict.fromkeys(n for p in pools.values() for n in p[: DEPTHS[-1]]))
                texts = [described(row_of[n], index.text(row_of[n]), told) for n in names]
                of = dict(zip(names, reranker.scores(asked[row["id"]], texts), strict=True))
            row |= {"pairs": len(of), "seconds": round(time.perf_counter() - started, 2)}
            row["arms"] = {
                f"{arm} at {k}": sorted(pool[:k], key=lambda n: of.get(n, 0.0), reverse=True)
                + pool[k:]
                for arm, pool in pools.items()
                for k in DEPTHS
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"mine": mine, "train": train, "score": score, "depths": depths}[sys.argv[1]](*sys.argv[2:])
