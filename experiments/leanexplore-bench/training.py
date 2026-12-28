"""Does training bge-small on Lean queries help the lookup? (README.md, fifth round)

usage: python training.py pairs <store> <cache dir> <repo root> <views.jsonl> <count> <out.jsonl> <bench.jsonl>...
       python training.py train <pairs.jsonl> <weights dir> <out.onnx> <minutes>
       python training.py embed <store> <cache dir> <repo root> <model.onnx or -> <out.npz> <shard> <shards> <stride>
       python training.py run <store> <cache dir> <repo root> <model.onnx> <vectors dir> <development.jsonl> <out.jsonl> <shard> <shards>

Only `train` needs training-requirements.txt. The data is untrusted: it is parsed as JSON, and its strings are only
embedded, scored and compared. The weights are read from safetensors, which holds no code.
"""  # noqa: E501

from __future__ import annotations

import json
import math
import random
import re
import sys
import time
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from descriptions import embedder_for, open_lookup, say
from tokenizers import Tokenizer

from physrag.dense.commands import MODELS_CACHE, LazyReranker
from physrag.dense.embed import Embedder, cpu_session
from physrag.dense.models import MODELS, local_path, read_verified
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.keyword import DEPTH, KeywordIndex, described, fuse

BASE = MODELS["bge-small-en-v1.5"]
SEED = 20261226
QUERY_TOKENS, TEXT_TOKENS = 128, 256
BATCH, SAME_MODULE = 64, 8
TOGETHER = 16  # texts of like length run together, so little is spent on padding
RATE, WARMUP, TEMPERATURE = 2e-5, 0.1, 0.02
HELD_OUT = 1000
RERANKED = 20
KINDS = r"(?:theorem|lemma|def|abbrev|instance|structure|class|inductive|noncomputable def)"
ASCII = {"≤": "<=", "≥": ">=", "→": "->", "↔": "<->", "∀": "forall", "≠": "!=", "ℕ": "Nat"}  # noqa: RUF001
STOP = frozenset(
    re.findall(
        r"\w+",
        "a an and are be by for from has have if in is it its of on or that the then there to with",
    )
)


def plain(text: str) -> str:
    """LaTeX as someone would type it into a search box."""
    text = re.sub(r"\\(?:text|mathbb|mathcal|mathrm|operatorname)\{([^}]*)\}", r"\1", text)
    return " ".join(re.sub(r"[\\${}]", " ", text).split())


def conclusion(signature: str) -> str:
    """What follows the last colon outside brackets."""
    depth, at = 0, 0
    for place, char in enumerate(signature):
        depth += (char in "([{⦃") - (char in ")]}⦄")
        if char == ":" and depth == 0 and signature[place : place + 2] != ":=":
            at = place + 1
            break
    return signature[at:].split(":=")[0].strip()


def ask(entry: dict[str, Any], draw: random.Random) -> str:
    """A search query that the declaration answers, in one of the forms people and agents use."""
    views, name = entry["views"], entry["concept_id"]
    prose = views.get("nl_informal_2") or views["nl_informal"]
    signature = views.get("lean_signature") or ""
    bare = re.sub(rf"^\s*{KINDS}\s+\S+\s*", "", signature).strip()
    form = draw.random()
    if form < 0.35:
        return plain(prose) if draw.random() < 0.7 else prose
    if form < 0.5:
        told = (entry.get("deconstruction") or {}).get("conclusions") or []
        found = [c for c in told if isinstance(c, str)]
        return plain(found[0] if found else prose)
    if form < 0.65:
        words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name)
        kept = [word.lower() for word in words if draw.random() < 0.85]
        return " ".join(kept or words) or name
    if form < 0.8 or not bare:
        words = [w for w in re.findall(r"[A-Za-z]{2,}", plain(prose)) if w.lower() not in STOP]
        chosen = sorted(draw.sample(range(len(words)), min(len(words), draw.randint(3, 7))))
        return " ".join(words[at] for at in chosen) or name
    formal = bare if draw.random() < 0.6 else f"⊢ {conclusion(bare)}"
    if draw.random() < 0.4:
        for sign, typed in ASCII.items():
            formal = formal.replace(sign, typed)
    return formal


def usable_entries(
    names: set[str], views: str, benches: Sequence[str]
) -> tuple[list[dict[str, Any]], int, random.Random]:
    """The entries that may be trained on, shuffled; how many were left out as answers of the
    benchmark; and the generator that shuffled them."""
    # Of the test queries only the answers' names are read, to keep those declarations out.
    barred = {
        answer["name"]
        for bench in benches
        for line in Path(bench).read_text(encoding="utf-8").splitlines()
        for answer in json.loads(line)["answers"]
    }
    usable, left_out = [], 0
    with Path(views).open(encoding="utf-8") as lines:
        for line in lines:
            entry = json.loads(line)
            if entry["concept_id"] in barred:
                left_out += 1
            elif entry["concept_id"] in names and entry["views"].get("nl_informal"):
                usable.append(entry)
    draw = random.Random(SEED)  # noqa: S311
    draw.shuffle(usable)
    return usable, left_out, draw


def pairs(
    store: str, cache: str, repo: str, views: str, count: str, out: str, *benches: str
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    row_of = {
        str(index.rows[r][4]): r for low, high in lookup.spans("mathlib") for r in range(low, high)
    }
    usable, left_out, draw = usable_entries(set(row_of), views, benches)
    chosen = usable[: int(count) + HELD_OUT]
    same = 0
    with Path(out).open("w", encoding="utf-8") as file:
        for entry in chosen:
            row = row_of[entry["concept_id"]]
            same += entry["views"]["nl_informal"] in told.get(row, "")
            with_description = (
                draw.random() < 0.7
            )  # Physlib's rows, and some of Mathlib's, lack one
            pair = {
                "query": ask(entry, draw),
                "text": described(row, index.text(row), told if with_description else {}),
                "module": entry["metadata"]["module_name"],
            }
            file.write(json.dumps(pair, ensure_ascii=False) + "\n")
    say("left out", left_out, "usable", len(usable))
    say("written", len(chosen), "whose own description is the index's word for word", same)


def batches(rows: list[dict[str, Any]], draw: random.Random) -> list[list[dict[str, Any]]]:
    """Batches made of small groups from one module each, so that some wrong answers are close."""
    modules = defaultdict(list)
    for row in rows:
        modules[row["module"]].append(row)
    groups = [
        found[at : at + SAME_MODULE]
        for found in modules.values()
        for at in range(0, len(found), SAME_MODULE)
    ]
    draw.shuffle(groups)
    flat = [row for group in groups for row in group]
    return [flat[at : at + BATCH] for at in range(0, len(flat) - BATCH + 1, BATCH)]


def own_embedder(tokenizer: bytes, graph: bytes, max_tokens: int) -> Embedder:
    session = cpu_session(graph, None)
    return Embedder(BASE, Tokenizer.from_str(tokenizer.decode()), session, max_tokens=max_tokens)


def train(source: str, weights: str, out: str, minutes: str) -> None:
    import torch
    from transformers import AutoModel

    torch.manual_seed(SEED)
    rows = [json.loads(line) for line in Path(source).read_text(encoding="utf-8").splitlines()]
    held, rows = rows[:HELD_OUT], rows[HELD_OUT:]
    plan = batches(rows, random.Random(SEED))  # noqa: S311
    model = AutoModel.from_pretrained(
        weights,
        local_files_only=True,
        use_safetensors=True,
        attn_implementation="sdpa",
        attention_probs_dropout_prob=0.0,  # with it, every attention matrix is kept in memory
    )
    tokenizer_bytes = (Path(weights) / "tokenizer.json").read_bytes()
    tokenizer = Tokenizer.from_str(tokenizer_bytes.decode())
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id(BASE.pad_token), pad_token=BASE.pad_token)

    def encode(texts: list[str], limit: int) -> Any:
        tokenizer.enable_truncation(limit)
        order = sorted(range(len(texts)), key=lambda at: len(texts[at]))
        parts = []
        for start in range(0, len(order), TOGETHER):
            found = tokenizer.encode_batch([texts[at] for at in order[start : start + TOGETHER]])
            ids = torch.tensor([e.ids for e in found])
            mask = torch.tensor([e.attention_mask for e in found])
            parts.append(model(input_ids=ids, attention_mask=mask).last_hidden_state[:, 0])
        back = torch.tensor(order).argsort()
        return torch.nn.functional.normalize(torch.cat(parts)[back], dim=-1)

    def both(batch: list[dict[str, Any]]) -> tuple[Any, Any]:
        queries = encode([BASE.query_prefix + row["query"] for row in batch], QUERY_TOKENS)
        return queries, encode([row["text"] for row in batch], TEXT_TOKENS)

    def check(when: str) -> Any:
        """MRR@10 on pairs never trained on, each query against all their texts."""
        model.eval()
        with torch.no_grad():
            parts = [both(held[at : at + BATCH]) for at in range(0, len(held), BATCH)]
        queries, texts = (torch.cat(side) for side in zip(*parts, strict=True))
        scores = queries @ texts.T
        places = (scores > scores.diagonal()[:, None]).sum(1) + 1
        score = sum(1 / p for p in places.tolist() if p <= 10) / len(places)
        say(when, "held-out MRR@10", round(100 * score, 1), "of", len(held))
        model.train()
        return texts

    check("before:")
    steps = len(plan)
    decay = [p for p in model.parameters() if p.ndim > 1]
    rest = [p for p in model.parameters() if p.ndim <= 1]
    groups = [{"params": decay, "weight_decay": 0.01}, {"params": rest, "weight_decay": 0.0}]
    optimiser = torch.optim.AdamW(groups, lr=RATE)
    warm = max(1, round(WARMUP * steps))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimiser, lambda n: min((n + 1) / warm, max(0.0, (steps - n) / max(1, steps - warm)))
    )
    started, losses = time.perf_counter(), []
    for step, batch in enumerate(plan, 1):
        queries, texts = both(batch)
        loss = torch.nn.functional.cross_entropy(
            queries @ texts.T / TEMPERATURE, torch.arange(len(batch))
        )
        optimiser.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimiser.step()
        schedule.step()
        losses.append(loss.item())
        if not math.isfinite(losses[-1]):
            raise SystemExit("the loss is not finite")
        elapsed = time.perf_counter() - started
        if step % 25 == 0 or step in (5, steps):
            recent = sum(losses[-25:]) / len(losses[-25:])
            say(f"step {step}/{steps} loss {recent:.3f} pairs/s {step * BATCH / elapsed:.1f}")
        if elapsed > 60 * float(minutes):
            say("STOPPED EARLY at the time limit, step", step, "of", steps)
            break
    texts = check("after:")

    class Hidden(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.inner = model

        def forward(self, ids: Any, mask: Any) -> Any:
            return self.inner(input_ids=ids, attention_mask=mask).last_hidden_state

    model.eval()
    sample = torch.ones((2, 8), dtype=torch.long)
    axes = {0: "batch", 1: "length"}
    torch.onnx.export(
        Hidden(),
        (sample, sample),
        out,
        input_names=["input_ids", "attention_mask"],
        output_names=["last_hidden_state"],
        dynamic_axes={"input_ids": axes, "attention_mask": axes, "last_hidden_state": axes},
        opset_version=17,
        dynamo=False,
    )
    exported = own_embedder(tokenizer_bytes, Path(out).read_bytes(), TEXT_TOKENS)
    got = exported.embed([row["text"] for row in held[:100]])
    worst = float(np.abs(got - texts[:100].numpy()).max())
    say("largest difference between the exported and the trained model", worst)
    if worst > 1e-3:
        raise SystemExit("the exported model differs from the trained one")


def embedder(cache: str, model: str, max_tokens: int) -> Embedder:
    models = Path(cache) / MODELS_CACHE
    tokenizer = read_verified(local_path(models, BASE, BASE.tokenizer), BASE.tokenizer)
    if model == "-":
        graph = read_verified(local_path(models, BASE, BASE.onnx), BASE.onnx)
    else:
        graph = Path(model).read_bytes()
    return own_embedder(tokenizer, graph, max_tokens)


def embed(
    store: str, cache: str, repo: str, model: str, out: str, shard: str, shards: str, stride: str
) -> None:
    lookup = open_lookup(store, repo)
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    mine = rows[:: int(stride)][int(shard) :: int(shards)]
    using = embedder(cache, model, TEXT_TOKENS)
    started = time.perf_counter()
    vectors = np.concatenate(
        [
            using.embed([described(r, lookup.index.text(r), told) for r in mine[at : at + 512]])
            for at in range(0, len(mine), 512)
        ]
    )
    say("embedded", len(mine), "in", round(time.perf_counter() - started), "s")
    np.savez(out, rows=np.array(mine), vectors=vectors)


def run(
    store: str,
    cache: str,
    repo: str,
    model: str,
    parts: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
) -> None:
    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    rows = [r for low, high in lookup.spans("mathlib") for r in range(low, high)]
    name = {r: str(index.rows[r][4]) for r in rows}
    both = {r: described(r, index.text(r), told) for r in rows}
    say("index", index.manifest["digest"], "Mathlib rows", len(rows), "described", len(told))
    keyword = KeywordIndex((r, name[r], both[r]) for r in rows)
    lookup_embedder = embedder_for(lookup, cache)
    channels = {}
    for arm, using in (("untrained", "-"), ("trained", model)):
        found = [np.load(p, allow_pickle=False) for p in sorted(Path(parts).rglob(f"{arm}-*.npz"))]
        owner = np.concatenate([part["rows"] for part in found])
        if len(set(owner.tolist())) != len(owner) or not set(owner.tolist()) <= set(rows):
            raise SystemExit(f"{arm}: the vectors don't match the index's rows")
        say(arm, "vectors", len(owner))
        vectors = np.concatenate([part["vectors"] for part in found])
        channels[arm] = (owner, vectors, embedder(cache, using, BASE.max_tokens))
    reranker = LazyReranker(threads=None, cache_dir=Path(cache))
    held = set(name.values())
    asked = [json.loads(line) for line in Path(queries).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for query in asked[int(shard) :: int(shards)]:
            text = query["query"].strip()
            answer = lookup.find(
                text,
                mathematics=True,
                per_library=DEPTH,
                embed=lambda q: lookup_embedder.embed([q], query=True),
            )
            meaning = [h.row for g in answer.groups if g.library.id == "mathlib" for h in g.hits]
            alone = dict.fromkeys(("untrained alone", "trained alone"), meaning)
            pools = dict.fromkeys(("shipped", "untrained", "trained"), meaning)
            of: dict[int, float] = {}
            seconds = 0.0
            if answer.mode == "words":  # an exact name is answered as it is
                words = keyword.best(text)
                pools["shipped"] = fuse(meaning, words)
                for arm, (owner, vectors, using) in channels.items():
                    cosines = vectors @ using.embed([text], query=True)[0]
                    best = [int(owner[at]) for at in np.argsort(-cosines, kind="stable")[:DEPTH]]
                    alone[f"{arm} alone"] = best
                    pools[arm] = fuse(best, words)
                needed = list(dict.fromkeys(r for pool in pools.values() for r in pool[:RERANKED]))
                started = time.perf_counter()
                scores = reranker.scores(text, [both[r] for r in needed])
                seconds = time.perf_counter() - started
                of = dict(zip(needed, scores, strict=True))
            arms = {
                arm: sorted(pool[:RERANKED], key=lambda r: of.get(r, 0.0), reverse=True)
                + pool[RERANKED:]
                for arm, pool in pools.items()
            }
            row = {
                "id": query["id"],
                "mode": answer.mode,
                "held": any(a["grade"] >= 2 and a["name"] in held for a in query["answers"]),
                "pairs": len(of),
                "seconds": round(seconds, 2),
                "arms": {arm: [name[r] for r in rs] for arm, rs in (arms | alone).items()},
            }
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    {"pairs": pairs, "train": train, "embed": embed, "run": run}[sys.argv[1]](*sys.argv[2:])
