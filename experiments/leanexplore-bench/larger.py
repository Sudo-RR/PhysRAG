"""Does a larger reranker help the lookup? (README.md, eighth round)

usage: python larger.py check <url> <weights dir> <server process id>
       python larger.py score <url> <tokenizer.json> <store> <cache dir> <repo root> <run5.jsonl> <development.jsonl> <out.jsonl> <shard> <shards> <arm>

<url> is llama.cpp's llama-server on this machine, with a Qwen3 reranker in 8 bits.
`check` compares it with the published weights, and needs training-requirements.txt. It stops the
server before it loads them, to make room.
"""  # noqa: E501

from __future__ import annotations

import json
import math
import os
import signal
import sys
import time
import urllib.request
from pathlib import Path

from bench import say

DEPTH = 30
TOKENS = 512
# The model's own prompt. Only the instruction is ours: written once, never tuned.
INSTRUCTION = (
    "Given a search query about mathematics in Lean 4, retrieve the Mathlib declaration it asks for"
)
BEFORE = (
    "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query and "
    'the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
    f"<|im_start|>user\n<Instruct>: {INSTRUCTION}\n<Query>: "
)
AFTER = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
COMPACT = "a continuous function on a compact set is bounded"
ADDITION = "addition of natural numbers is commutative"
ADD_COMM = "theorem Nat.add_comm (n m : Nat) : n + m = m + n"
SAMPLES = [
    (COMPACT, "theorem IsCompact.exists_bound_of_continuousOn"),
    (COMPACT, ADD_COMM),
    (ADDITION, ADD_COMM),
    (ADDITION, "theorem Nat.mul_comm (n m : Nat) : n * m = m * n"),
    ("Nat.Prime infinite", "theorem Nat.exists_infinite_primes (n : Nat) : \u2203 p, n \u2264 p"),
    ("Nat.Prime infinite", "def Real.sqrt (x : Real) : Real"),
]


def prompt(query: str, text: str) -> str:
    # A text can't close its turn and open another.
    query, text = (part.replace("<|im_", "<| im_") for part in (query, text))
    return f"{BEFORE}{query}\n<Document>: {text}{AFTER}"


def served(url: str, query: str, text: str) -> float:
    """How sure the model is of "yes" against "no" as its next word, as its authors score a pair."""
    asked = {
        "prompt": prompt(query, text),
        "n_predict": 1,
        "n_probs": 100,
        "temperature": 0,
        "cache_prompt": True,
    }
    request = urllib.request.Request(  # noqa: S310
        f"{url}/completion", json.dumps(asked).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=600) as reply:  # noqa: S310
        found = json.load(reply)["completion_probabilities"][0]["top_logprobs"]
    of = {word["token"]: float(word["logprob"]) for word in found}
    if "yes" not in of and "no" not in of:
        raise SystemExit("the model answered neither yes nor no")
    least = min(of.values())  # a word outside the first 100 is less likely than any of them
    gap = of.get("no", least) - of.get("yes", least)
    return 1 / (1 + math.exp(gap))


def check(url: str, weights: str, process: str) -> None:
    """The 8-bit scores must be near those of the published weights."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    quick = [served(url, *pair) for pair in SAMPLES]
    say("8-bit", [round(s, 3) for s in quick])
    os.kill(int(process), signal.SIGTERM)
    tokenizer = AutoTokenizer.from_pretrained(weights, local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(
        weights, local_files_only=True, use_safetensors=True, dtype=torch.bfloat16
    ).eval()
    yes, no = (tokenizer.convert_tokens_to_ids(word) for word in ("yes", "no"))
    exact = []
    with torch.no_grad():
        for pair in SAMPLES:
            ids = tokenizer(prompt(*pair), return_tensors="pt", add_special_tokens=False)
            last = model(**ids, logits_to_keep=1).logits[0, -1].float()
            exact.append(float(torch.softmax(last[[yes, no]], 0)[0]))
    say("published", [round(s, 3) for s in exact])
    worst = max(abs(a - b) for a, b in zip(quick, exact, strict=True))
    say("largest difference", round(worst, 4))
    if worst > 0.1:
        raise SystemExit("the 8-bit model differs from the published one")


def score(
    url: str,
    tokenizer: str,
    store: str,
    cache: str,
    repo: str,
    before: str,
    queries: str,
    out: str,
    shard: str,
    shards: str,
    arm: str,
) -> None:
    from descriptions import open_lookup
    from tokenizers import Tokenizer

    from physrag.dense.commands import MODELS_CACHE
    from physrag.lookup.descriptions import load_descriptions
    from physrag.lookup.keyword import described

    lookup = open_lookup(store, repo)
    index = lookup.index
    told = load_descriptions(lookup, Path(cache) / MODELS_CACHE)
    row_of: dict[str, int] = {}
    for low, high in lookup.spans("mathlib"):
        for r in range(low, high):
            row_of.setdefault(str(index.rows[r][4]), r)
    cut = Tokenizer.from_file(tokenizer)
    asked = {
        q["id"]: q["query"].strip()
        for q in map(json.loads, Path(queries).read_text(encoding="utf-8").splitlines())
    }

    def shortened(name: str) -> str:
        text = described(row_of[name], index.text(row_of[name]), told)
        offsets = cut.encode(text, add_special_tokens=False).offsets
        return text if len(offsets) <= TOKENS else text[: offsets[TOKENS - 1][1]]

    earlier = [json.loads(line) for line in Path(before).read_text(encoding="utf-8").splitlines()]
    with Path(out).open("w", encoding="utf-8") as file:
        for row in earlier[int(shard) :: int(shards)]:
            pool = row["arms"]["shipped"]
            of: dict[str, float] = {}
            started = time.perf_counter()
            if row["mode"] == "words":  # an exact name is answered as it is
                query = asked[row["id"]]
                of = {n: served(url, query, shortened(n)) for n in dict.fromkeys(pool[:DEPTH])}
            seconds = time.perf_counter() - started
            row |= {"pairs": len(of), "seconds": round(seconds, 2), "scores": of}
            order = sorted(pool[:DEPTH], key=lambda n: of.get(n, 0.0), reverse=True)
            row["arms"] = {arm: order + pool[DEPTH:]}
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
            file.flush()
            say(row["id"], len(of), round(seconds), "s")


if __name__ == "__main__":
    {"check": check, "score": score}[sys.argv[1]](*sys.argv[2:])
