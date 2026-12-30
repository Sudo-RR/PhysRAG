"""The larger model's vectors for an index's rows, made in parallel, as a seed for `physrag dense update --large-seed`

usage: python seed.py <store> <cache dir> <out.npz> <shard> <shards>

Each row's text is the one the update will embed: Mathlib's description, if any, then the index's text. Texts are only
embedded.
"""  # noqa: E501

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

from physrag.dense.commands import large_spec
from physrag.dense.index import DenseIndex, text_digests
from physrag.dense.store import live_index


def main(store: str, cache: str, out: str, shard: str, shards: str) -> None:
    index = DenseIndex(live_index(Path(store)), verify=True)
    large = large_spec(Path(cache), None, None)
    rows = range(int(shard), len(index.rows), int(shards))
    texts = large.texts([str(index.rows[r][4]) for r in rows], [index.text(r) for r in rows])
    started = time.perf_counter()
    vectors = large.embedder.embed(texts).astype(np.float16)
    took = time.perf_counter() - started
    np.savez(out, digests=text_digests(texts), vectors=vectors)
    sys.stdout.write(f"{len(texts)} texts in {took:.0f} s: {len(texts) / took:.2f} a second\n")


if __name__ == "__main__":
    main(*sys.argv[1:])
