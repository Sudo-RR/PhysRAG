"""Vectors for every declaration, reusing those of PhysRAG's daily index where the text is the same.

Usage: python prepare.py WORK_DIR INDEX_STORE MODELS_DIR   (after records.py)
"""

import os
import sys
from pathlib import Path

import numpy as np
from trial import EMBEDDING, choose, corpus, say

from physrag.dense import embed
from physrag.dense.index import DenseIndex, text_digests
from physrag.dense.models import pinned
from physrag.dense.store import IndexStore

MOST = 60_000
"""More texts than this to embed would take hours: the index is not the one expected."""

work, store, models = map(Path, sys.argv[1:4])
rows = corpus(work)
say("declarations", len(rows), "| tasks", len(choose(rows)))
embedder = embed.load(pinned()[EMBEDDING], models, max_tokens=512, threads=os.cpu_count())
current = IndexStore(store).current()
if current is None:
    sys.exit("no index in the store")
index = DenseIndex(current, verify=True)
if index.manifest["model"] != embedder.model.fingerprint():
    sys.exit("the index was made with another model")
if index.manifest["parameters"]["max_tokens"] != embedder.max_tokens:
    sys.exit("the index was made with another token limit")
have = {digest.tobytes(): row for row, digest in enumerate(np.asarray(index.digests))}
known = [have.get(digest.tobytes(), -1) for digest in text_digests([row[8] for row in rows])]
missing = [i for i, row in enumerate(known) if row < 0]
say("reused", len(rows) - len(missing), "| to embed", len(missing))
if len(missing) > MOST:
    sys.exit("too many texts are not in the index")
vectors = np.asarray(index.vectors[np.maximum(known, 0)], dtype=np.float32)
vectors[missing] = embedder.embed([rows[i][8] for i in missing])
np.save(work / "vectors.npy", vectors.astype(np.float16))
