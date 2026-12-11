# Context engine V2 experiment

Scripts behind [docs/context-engine.md](../../docs/context-engine.md). Each was run from this folder with `python -I`, with this checkout's environment.

| Script | What it does | Log or result |
| --- | --- | --- |
| `build_index.py` | Builds the V2 index from City's frozen v1 bundle, with `evidence.bin` for packets. `--representation a` reuses V1's text and vectors for names V1 holds; `--donor` reuses vectors of another index. | `build_index.log` |
| `evaluate.py` | V1 against V2 on one split, and both cut to shared names. | `evaluate.log`, `results/eval-tuning.json` |
| `representation_c.py` | A against B against C on 150 tuning queries' pools of 50. | `representation_c.log`, `results/representation.json` |
| `packets.py` | Packet bytes and speed against source reads, for tuning answers. | `results/packets.json` |

Lookup latency and memory came from `experiments/graph-retrieval/latency.py runs/v2-index <cache> . - 300`.

## How the V2 index was made

```text
python -I build_index.py <bundle.json> runs/eval-index <models> runs/v2-index-noinst --representation a
python -I build_index.py <bundle.json> runs/eval-index <models> runs/v2-index --representation a --donor runs/v2-index-noinst
```

**The two runs:**
- **The first run** still had the unnamed-instance filter that the docs describe as a bug. Its 66,877 new embeddings were reused by the second run, which embedded only 19,039.
- **The second run** is digest `sha256:d0ccf27e…`.

**Inputs:**
- City's frozen v1 release: `bundle.json`, checked by `physrag graph build`'s reader rules;
- the frozen V1 index `sha256:779ff9e4…`;
- the model `bge-small-en-v1.5`;
- the graph `sha256:6135e584…`;
- the tuning query vectors from `experiments/hierarchical-retrieval`;
- for `packets.py`, Git caches of Mathlib and Physlib at the index's commits, read with `git cat-file` only.
