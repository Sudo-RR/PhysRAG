---
license: apache-2.0
pretty_name: PhysRAG lookup index
tags:
  - lean4
  - mathlib
  - physlib
  - retrieval
  - embeddings
---

# PhysRAG lookup index

The index [PhysRAG](https://github.com/Sudo-RR/PhysRAG) searches: every declaration of
PhyslibFrontier, Physlib and Mathlib, at the commits PhyslibFrontier's `lake-manifest.json` pins,
with its text, bge-small-en-v1.5 vectors and Qwen3-Embedding-0.6B vectors (the latter of each text after its description, if it has one). GitHub Actions
rebuilds it soon after PhyslibFrontier changes and commits each new index here.

## Use

```bash
physrag dense download --store ~/.physrag/store                  # the newest (main)
physrag dense download --store ~/.physrag/store --revision <sha> # pinned to one commit
```

`physrag dense download` resolves the revision to a full commit SHA, fetches every file from
that commit and checks each against the SHA-256 in `manifest.json` before using it.

## Versions

- **`main`** is always the newest index.
- **Each commit is one whole index**, titled `Index <time>`, the UTC time the rebuild started:
  that title is how `physrag dense download` names it. Pin a version by its full commit SHA.
- **A commit's `manifest.json`** records each source's URL and commit, the extraction version,
  the models with their files' SHA-256, and every index file's SHA-256.
- **A daily check** downloads `main`, checks every file against its manifest, and checks that
  the index is under a day old or as new as PhyslibFrontier, and that its ranked lookup scores
  no lower than the combined search on PhysRAG's known-answer queries. A failure is reported to
  the maintainer.
- At most one index is published an hour. The history may be squashed by the maintainer to keep
  the repository small, so a pin may stop working after that.
- **A rollback** commits an earlier commit's files again, as a new commit on `main`.

## Files

| File | What it holds |
| --- | --- |
| `manifest.json` | sources and their commits, models, counts, every file's SHA-256 |
| `records.json` | each declaration's source, path, line, kind and name |
| `texts.bin`, `text-offsets.npy`, `text-digests.npy` | the text embedded for each declaration, and its SHA-256 |
| `vectors.npy` | bge-small-en-v1.5 vectors, float32 unit vectors |
| `large-vectors.npy`, `large-digests.npy` | Qwen3-Embedding-0.6B vectors, float16 unit vectors, for the ranked lookup, and the SHA-256 of each text they embed |
| `uses.npy` | how often each full name, and the last part of each name, is written in the sources |

## Sources and licences

Built from source text only; nothing is compiled. PhyslibFrontier, Physlib and Mathlib are
Apache-2.0. The Qwen3 vectors embed, for Mathlib declarations, descriptions from
[FrenzyMath/lsv2-mathlib-v4.28.0-rc1-jsonl](https://huggingface.co/datasets/FrenzyMath/lsv2-mathlib-v4.28.0-rc1-jsonl)
(Apache-2.0). This index is Apache-2.0. How it is built, and every measurement of its quality, is in
PhysRAG's repository: `docs/lookup.md` and `experiments/`.
