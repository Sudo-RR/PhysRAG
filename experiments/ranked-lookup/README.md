# The ranked lookup

Status: plan written on 29 December 2026, before the ranked lookup was trained or scored on a real index.

**What it is.** `physrag lookup --ranked DIR` (also `mcp` and `serve`): the [fast tests](../close-gap/README.md) of steps 1 to 3,
built into the lookup.
- **Candidates** for each library from four searches: by meaning (bge-small), by keyword (with Mathlib's descriptions), their
  fusion as `--combined` makes it, and by meaning with **Qwen3-Embedding-0.6B** over each declaration's description and text, if
  the index holds its vectors (`physrag dense update --large`).
- **Signals** of each candidate, from `physrag.lookup.ranker`: where each search placed it, its scores, words it shares with the
  query, **how often its name is used** in the sources (`uses.npy`, which every index now holds), **order-aware matches** of the
  query with its statement and name, and the form of the query.
- **Trees** (LightGBM): the first choose 30 for the reranker, the second order them with the reranker's scores too.

**Qwen through PhysRAG's own runtime.** Run by onnxruntime, Qwen3-Embedding-0.6B's 8-bit export (onnx-community, of the Apache-2.0
model) scored 76.8 on step 3's sample, against 78.5 run by llama.cpp and 67.4 for bge-small on the same texts; on plain English 73.7,
against 79.2 and 65.0 ([run 52544005063](https://github.com/Sudo-RR/PhysRAG/actions/runs/52544005063)). It is run one text at a
time: the 8-bit model scales activations over a whole batch, so a vector would otherwise depend on its batch (cosine 0.94 between the
same text alone and batched). One text at a time it embeds 4.2 texts a second on a runner, so all of Mathlib and Physlib, about
360,000 texts, take about 72 minutes on 20 runners, once; an update embeds only new texts.

**Tonight's run** (`.github/workflows/ranked-train.yml`, from 22:00):
1. Qwen's vectors of every row of the index of 28 December 2026, in parallel, then that index built again at the same commits with
   use counts and those vectors.
2. Training questions as in the tenth round (PhysRAG's own tuning queries and 4,000 made from Math2Vec's views), less any that
   share an answer with a benchmark query or a new query. Their signals are read through the lookup's own code.
3. The trees, trained as in the tenth round: LambdaRank, 200 rounds of 15 leaves, nothing tuned.
4. `--combined` and the ranked lookup answer the benchmark's 640 development queries and the 1,000 new queries, each through the
   code a user runs. Scored by strict MRR@10, with LeanExplore's results on the new queries beside them.

**Known in advance.** The new queries have been used twice, so their score is not unseen; a new set is needed for that. The
development queries were developed on. The ranked lookup is trained on Mathlib questions only; on Physlib it is untested.
**Nothing changes the default:** `--combined` stays the lookup's best until a result on unseen queries says otherwise.
