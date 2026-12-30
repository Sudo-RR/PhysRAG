"""Score pairs.py's candidates with another cross-encoder, on CPU, and time it (README.md)

usage: python score_pairs.py <model> <pairs.jsonl> <out.jsonl> <shard> <shards>

Models are pinned by revision in MODELS. Each query's 30 pairs are scored in one batch, as the lookup does, and the
seconds per query are recorded. Runs in its own environment (torch, sentence-transformers, mxbai-rerank): nothing here
is shipped.
"""  # noqa: E501

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

MODELS = {
    "bge-reranker-v2-m3": ("BAAI/bge-reranker-v2-m3", "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"),
    "mxbai-rerank-base-v2": (
        "mixedbread-ai/mxbai-rerank-base-v2",
        "3ea9d4dffa7d12a4f366be8e275c349de9fc9865",
    ),
    "granite-reranker-r2": (
        "ibm-granite/granite-embedding-reranker-english-r2",
        "d09d3d6971b689bf9c23839e45a470874d46e13a",
    ),
}
MAX_TOKENS = 512


def scorer(name: str):  # type: ignore[no-untyped-def]
    repo, revision = MODELS[name]
    if name.startswith("mxbai"):
        from mxbai_rerank import MxbaiRerankV2

        model = MxbaiRerankV2(
            repo,
            device="cpu",
            torch_dtype="float32",
            max_length=MAX_TOKENS,
            tokenizer_kwargs={"revision": revision},
            revision=revision,
        )
        return lambda q, texts: [
            r.score
            for r in sorted(
                model.rank(q, texts, return_documents=False, top_k=len(texts)),
                key=lambda r: r.index,
            )
        ]
    from sentence_transformers import CrossEncoder

    model = CrossEncoder(repo, revision=revision, device="cpu", max_length=MAX_TOKENS)
    return lambda q, texts: model.predict([(q, t) for t in texts], batch_size=len(texts)).tolist()


def main(name: str, pairs: str, out: str, shard: str, shards: str) -> None:
    score = scorer(name)
    with Path(pairs).open(encoding="utf-8") as file:
        rows = [json.loads(line) for line in file][int(shard) :: int(shards)]
    with Path(out).open("w", encoding="utf-8") as file:
        for r in rows:
            start = time.perf_counter()
            scores = [float(s) for s in score(r["query"], r["texts"])]
            seconds = time.perf_counter() - start
            file.write(
                json.dumps({"id": r["id"], "rows": r["rows"], "scores": scores, "seconds": seconds})
                + "\n"
            )


if __name__ == "__main__":
    main(*sys.argv[1:])
