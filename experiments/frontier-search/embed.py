"""Vectors for the queries and the corpus, reusing the frozen index's where the text is the same.

Usage: python embed.py FROZEN_INDEX_DIR MODELS_DIR WORK_DIR   (needs the `dense` extra)
"""

import hashlib
import sys
from pathlib import Path

import numpy as np
from common import load, say

from physrag.dense import embed
from physrag.dense.models import pinned

MAX_LOCAL = 6000

index, models, work = map(Path, sys.argv[1:4])
rows, queries = load(work / "corpus.json"), load(work / "queries.json")
frozen = np.load(index / "text-digests.npy")
have = {bytes(digest): row for row, digest in enumerate(frozen)}
known = [have.get(hashlib.sha256(row[8].encode()).digest(), -1) for row in rows]
missing = [i for i, row in enumerate(known) if row < 0]
say("rows", len(rows), "| to embed", len(missing))
if len(missing) > MAX_LOCAL:
    sys.exit("too many texts for a local run: they don't match the frozen index")
embedder = embed.load(pinned()["bge-small-en-v1.5"], models, max_tokens=512, threads=8)
asked = embedder.embed([q["query"] for q in queries], query=True)
np.save(work / "query-vectors.npy", asked)
stored = np.load(index / "vectors.npy", mmap_mode="r")
vectors = stored[np.maximum(known, 0)].astype(np.float32)
vectors[missing] = embedder.embed([rows[i][8] for i in missing])
np.save(work / "vectors.npy", vectors)
