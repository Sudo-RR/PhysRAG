"""Can PhysRAG's own runtime, onnxruntime, run Qwen3-Embedding-0.6B fast enough, and does it agree with llama.cpp?

usage: python onnx_check.py <model.onnx> <tokenizer.json> <texts.jsonl> <llama.cpp server> <count>

The texts are untrusted: they are only embedded.
"""  # noqa: E501

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
from probe import post, read

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "leanexplore-bench"))

from descriptions import say

LONG = 1000
TOKENS = 512
BATCH = 8


def main(model: str, tokenizer_file: str, texts: str, server: str, count: str) -> None:
    import onnxruntime
    from tokenizers import Tokenizer

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    session = onnxruntime.InferenceSession(model, options, providers=["CPUExecutionProvider"])
    say("inputs", [(i.name, i.shape, i.type) for i in session.get_inputs()][:4])
    tokenizer = Tokenizer.from_file(tokenizer_file)
    probe = tokenizer.encode("hello world")
    say("hello world ->", probe.tokens)
    end = tokenizer.token_to_id("<|endoftext|>")
    pad = end
    names = {i.name for i in session.get_inputs()}
    shapes = {i.name: i.shape for i in session.get_inputs()}
    rows = read(texts)[: int(count)]
    inputs = [f"{r['described']}\n{r['text']}".strip()[:LONG] for r in rows]

    def embed(batch: list[str]) -> np.ndarray:
        ids = [tokenizer.encode(t).ids[: TOKENS - 1] for t in batch]
        ids = [i if i and i[-1] == end else [*i, end] for i in ids]
        width = max(map(len, ids))
        input_ids = np.array([[pad] * (width - len(i)) + i for i in ids], dtype=np.int64)
        mask = np.array([[0] * (width - len(i)) + [1] * len(i) for i in ids], dtype=np.int64)
        feed = {"input_ids": input_ids, "attention_mask": mask}
        if "position_ids" in names:
            feed["position_ids"] = np.clip(np.cumsum(mask, axis=1) - 1, 0, None)
        for extra in sorted(names - feed.keys()):
            if not extra.startswith("past_key_values."):
                raise SystemExit(f"the model also wants {extra}")
            heads, size = shapes[extra][1], shapes[extra][3]
            feed[extra] = np.zeros((len(ids), heads, 0, size), dtype=np.float32)
        states = session.run(["last_hidden_state"], feed)[0]
        last = states[:, -1, :]
        return last / np.linalg.norm(last, axis=1, keepdims=True)

    started = time.perf_counter()
    mine = np.concatenate([embed(inputs[at : at + BATCH]) for at in range(0, len(inputs), BATCH)])
    took = time.perf_counter() - started
    say(
        "onnxruntime:",
        len(inputs),
        "texts in",
        round(took),
        "s:",
        round(len(inputs) / took, 2),
        "a second",
    )
    theirs = []
    for at in range(0, len(inputs), 16):
        data = post(server, "/v1/embeddings", {"input": inputs[at : at + 16]})["data"]
        theirs += [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
    other = np.asarray(theirs, dtype=np.float32)
    other /= np.linalg.norm(other, axis=1, keepdims=True)
    agree = (mine * other).sum(axis=1)
    say(
        "cosine with llama.cpp: mean",
        round(float(agree.mean()), 4),
        "lowest",
        round(float(agree.min()), 4),
    )
    ranks = np.argsort(-(mine @ mine.T), axis=1)[:, :10]
    other_ranks = np.argsort(-(other @ other.T), axis=1)[:, :10]
    shared = np.mean([len(set(a) & set(b)) / 10 for a, b in zip(ranks, other_ranks, strict=True)])
    say("nearest ten shared with llama.cpp's:", round(float(shared), 3))


if __name__ == "__main__":
    main(*sys.argv[1:])
