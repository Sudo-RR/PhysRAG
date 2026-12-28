# Dense retrieval prototype

`physrag dense` embeds every declaration in the indexed sources with a pinned model and searches the vectors exactly. It exists to measure candidate models for the text slot of [ADR 0004](adr/0004-retrieval-models.md) (proposed): their speed, their size, and later their quality on the development split. It is not the search service, and its results are not evaluation results.

[`physrag lookup`](lookup.md) searches the same index, with its hits grouped by library.

## How it works

1. **Read.** The Lean files under each source's roots, except the modules its `exclude` list leaves out, are read from Git objects at a pinned commit, by the same reader as baseline A (`src/physrag/benchmark/lean_files.py`). Nothing is checked out, built or run.
2. **Find declarations.** Declarations are found as baseline A finds them, by reading the source text without elaborating it. Names made by macros or `variable` binders are invisible here. Extraction v2, since 8 December 2026:
   - declarations without a name, mostly anonymous instances, are left out;
   - the declarations that Mathlib's `@[to_additive]` attribute makes, such as `add_comm` from `mul_comm`, are added, named by Mathlib's own rules ([below](#additive-declarations)).
   - Extraction v3, since 28 December 2026: a statement holds no comments, and doesn't end inside brackets or at the `:=` of a `let` in it. Before, about 2% of statements were cut short.
3. **Represent.** Each declaration becomes one text, representation v1 (`src/physrag/dense/records.py`):
   - its kind and full name;
   - the name split into words: `poissonBracket_comm` gives `poisson bracket comm`;
   - its module;
   - its doc comment;
   - its statement, up to the first `:=`, `where`, pattern-matching arm or blank line.

   Doc comments and statements are each cut to 1,500 characters, and the tokenizer keeps at most `--max-tokens` tokens (default 512).
4. **Embed.** The model's own tokenizer and ONNX graph run on ONNX Runtime's CPU provider, shortest text first, one text per call unless `--batch-size` says otherwise (see [Measurements](#measurements)). The last hidden state is pooled (the first token's state, or the mean over real tokens, as the model specifies) and scaled to unit length.
5. **Index.** The vectors go to `vectors.npy` (float32), the SHA-256 of each row's text to `text-digests.npy`, the rows' source, path, line, kind and name to `records.json`, and a `manifest.json` records the model's fingerprint, the representation, the extraction, each source's commit, rows and additive declarations, the files' SHA-256 and the measurements. This is index format version 2. The text digests let [`physrag dense update`](lookup.md#keeping-it-current) copy the vectors of texts an earlier index already holds. An index made before them, version 1, must be built again. An index also keeps each row's text, in `texts.bin` (UTF-8, one after another) and `text-offsets.npy` (where each starts), for [re-ranking](lookup.md#re-ranking). These two are optional: an index of format version 2 made before them opens and searches as before, and the next `physrag dense update` adds them, copying every vector.
6. **Search.** The query gets the model's query prefix, is embedded the same way, and is compared with every row by a matrix product over a read-only memory map. There is no approximation: this is the exact reference a faster index will be measured against. Ties go to the lower row.

## Additive declarations

Lean makes `add_comm` when it elaborates `@[to_additive] theorem mul_comm`. No file declares `add_comm`, so a reader of source text would not see it. `src/physrag/dense/additive.py` follows the attribute's rules, from Mathlib's `Mathlib/Tactic/Translate`, on the text:

1. **Find** each `to_additive` attribute outside comments and strings:
   - in an `@[...]` list followed by a named declaration, with only blank space, comments and other lists between them;
   - in an `attribute [...]` command, whose names are looked up in the namespaces open where it stands;
   - in an `insert_to_additive_translation` command.
2. **Read** its arguments: `existing`, `self` or `none`; options in parentheses, which are skipped; an explicit name; a doc comment.
3. **Name** the additive declaration as Mathlib's `targetName` does. `guessName`, with Mathlib's dictionaries as of commit `e97ceade1435`, renames the last part of the name. The namespace is translated through the translations the source itself declares, so `MonoidHom.map_mul` gives `AddMonoidHom.map_add`. An explicit name keeps the original's depth unless it starts with `_root_`.
4. **Keep** it only if no file of the source declares that name and another file uses it: its full name, a suffix of two or more parts, or, if the namespace is unchanged, its last part. The maintainer chose this on 8 December 2026: a name nobody uses is the likeliest to be named wrong.

Each kept declaration is a row of its own. It points at the declaration it is made from, with the same kind and module. Its doc comment is the attribute's, or else the original's with "product", "multiplicative" and "multiplication" in additive words. Its statement is the original's, with its name, the names the source translates, `∏`, `*`, `/`, `⁻¹` and the identity `1` in additive form; a `1` beside `+` or `-`, or in an exponent, is a number and stays. Powers and scalar actions are left as they are. The statement is only embedded, never shown, so these approximations affect ranking only.

At Mathlib `e97ceade1435` (5 December 2026), 15,562 declarations carry the attribute in an `@[...]` list and commands name 188 more. That gives 15,341 additive names, of which 4,421 are kept. Physlib at `22985cd1281c` has none that another file uses. Not covered:
- what the attribute makes besides the main declaration: structure fields, `simps` lemmas, equation lemmas;
- attributes on `alias`, `example` and anonymous instances;
- `to_additive_name_hint` commands, which change the rules within one file, and translations Mathlib registers in code;
- a name that other files use only through dot notation, as in `f.map_add`, unless its namespace is unchanged.

Reading the attributes takes time linear in a file's length, whatever the file holds, and the table of names a source uses holds at most 4,000,000 entries (threat T08).

## Models

Only pinned files are loaded (`src/physrag/dense/models.py`). [Threat T25](threat-model.md#t25-tampered-or-substituted-model-and-index-files) lists the controls.

| ID | Licence | Revision | Dimensions | Pooling | ONNX graph | Query prefix |
| --- | --- | --- | ---: | --- | ---: | --- |
| `bge-small-en-v1.5` | MIT | `5c38ec7c405e` | 384 | first token | 133 MB | `Represent this sentence for searching relevant passages: ` |
| `jina-embeddings-v2-base-code` | Apache-2.0 | `516f4baf13de` | 768 | mean | 642 MB | none |

The lookup's optional reranker, `gte-reranker-modernbert-base` (Apache-2.0, revision `f7481e605550`, ONNX graph 599 MB), is pinned the same way and fetched with the same command ([Re-ranking](lookup.md#re-ranking)).

Adding a model means pinning its revision, its files' sizes and digests, its pooling and its prefixes, after reading its licence and model card. Any model download needs a maintainer's approval first.

## Measurements

Measured on 5 December 2026, on one laptop. It is not the reference host of [§10.6](../SPECIFICATION.md#106-performance-and-reliability), so no figure here counts toward a gate. Nothing here measures retrieval quality.

- **Machine:** Intel Core Ultra 7 155U (12 cores, 14 threads), 31.5 GB of memory, Windows 11, on mains power with the Balanced power plan. Python 3.12.16 and ONNX Runtime 1.32.0.
- **Corpus:** the commits baseline A was measured at. Physlib `22985cd1281c` has 1,707 files and 29,159 declarations; Mathlib `e97ceade1435` has 8,755 files and 263,114. That is 292,273 in all.
- **Memory** is the process's peak working set, read from Windows when the command ends.

### Text length

Representation v1, per declaration:

| Source | Characters: mean, median, 90th percentile | bge-small tokens: mean, median, 90th, 99th percentile | jina tokens: mean, median, 90th, 99th percentile | Over 256 tokens (bge-small) | Over 512 tokens (bge-small) |
| --- | --- | --- | --- | ---: | ---: |
| Physlib | 353, 324, 549 | 125, 113, 199, 337 | 123, 110, 195, 340 | 3.5% | 0.1% |
| Mathlib | 247, 221, 386 | 91, 82, 143, 253 | 92, 82, 144, 259 | 0.9% | under 0.05% |

The default limit of 512 tokens cuts almost nothing: 0.03% of Mathlib's bge-small tokens. A limit of 256 would cut 3.5% of Physlib's declarations, and was only 5% faster in the thread profile below: 19.4 against 18.4 declarations per second.

### Batch size and threads

bge-small on 192 Physlib declarations, the batch sizes interleaved, three runs each:

| Texts per call | Declarations per second |
| ---: | ---: |
| 1 | 24.0 (23.8, 24.3, 23.9) |
| 2 | 23.0 (22.4, 23.6, 23.1) |
| 8 | 18.9 (18.6, 19.0, 19.2) |
| 32 | 16.4 (16.1, 16.9, 16.4) |

The full runs agree, by less than the profile suggests:
- **bge-small, all of Physlib:** 1,174 s one at a time against 1,397 s in batches of 32, 19% faster.
- **jina, a 1,000-declaration sample of Physlib:** 166 s against 248 s, 33% faster.

Both pairs gave byte-identical vectors, so the batch size changes only the time. One text per call is therefore the default.

ONNX Runtime's default thread count was the fastest. bge-small on 320 Physlib declarations, in batches of 32, gave 18.4 declarations per second with the default, 17.3 with 8 threads, 14.4 with 4 and 13.4 with 2.

### Embedding time

| Model | Source | Declarations | Seconds | Per second | Peak memory |
| --- | --- | --- | ---: | ---: | ---: |
| bge-small | Physlib | all 29,159 | 1,174 | 24.8 | 494 MiB |
| bge-small | Physlib | sample of 2,000 | 80 | 25.0 | 458 MiB |
| bge-small | Mathlib | sample of 2,000 | 55 | 36.4 | 576 MiB |
| jina | Physlib | sample of 1,000 | 166 | 6.0 | 1,924 MiB |
| jina | Mathlib | sample of 1,000 | 126 | 7.9 | 1,925 MiB |

Samples are drawn with `--sample`, by SHA-256 of a fixed seed and each declaration's place, so they follow each source's mix of lengths. The 2,000-declaration Physlib sample predicted the full run's time to within 0.4%. A sampled index records its sample in its manifest, and every search report from it repeats it, so its results are never mistaken for the whole corpus's.

Estimated from the samples, the whole corpus would take:

| Model | Physlib | Mathlib | Both | Vectors on disk |
| --- | ---: | ---: | ---: | ---: |
| bge-small | 20 min (measured) | 2.0 h | 2.3 h | 449 MB |
| jina | 1.3 h | 9.2 h | 10.6 h | 898 MB |

jina takes 4 to 5 times as long per declaration as bge-small, and 3 to 4 times the memory.

### Search

Each search run is 35 queries, the seven [smoke queries](../benchmarks/queries/smoke.yaml) five times over, with `k` = 20, in one process. The files had just been written, so the operating system's file cache was warm. Each figure is from one run, or the range over two.

The full-size indexes hold the real records of all 292,273 declarations, with random unit vectors in place of embeddings. An exact scan's time depends only on the number of rows and dimensions, not on the values, so they time the search at full size; their hits mean nothing.

| Index | Rows | Dimensions | Open | Model load | Query p50 | Query p95 | Embedding p50 | Scan p50 | Peak memory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| bge-small, Physlib | 29,159 | 384 | 0.14 s | 0.60 s | 10.8 ms | 66.6 ms | 9.0 ms | 2.1 ms | 554 MiB |
| bge-small, full size | 292,273 | 384 | 0.40–0.46 s | 0.68–0.83 s | 30.7–30.8 ms | 37.3–40.3 ms | 10.4–10.5 ms | 20.5–21.0 ms | 889 MiB |
| jina, full size | 292,273 | 768 | 0.37–0.42 s | 2.0–2.5 s | 59.6–65.8 ms | 66.2–81.4 ms | 24.2–28.4 ms | 36.2–37.1 ms | 2,295 MiB |

With `--verify`, opening also hashes both files: 0.89 s at 384 dimensions and 1.30 s at 768.

What these show:
- **The scan grows with the index.** Ten times the rows took about ten times as long at 384 dimensions. At full size it is twice the cost of embedding the query with bge-small.
- **One query at full size took well under a second** with either model. §10.6's budget is 2 s at the 95th percentile for the whole hybrid search, at 10 concurrent clients, on the reference host; none of that was tested here.
- **Memory holds the touched vectors.** The vectors are memory-mapped, and a scan reads all of them, so the peak includes the whole file as well as the model.

### Not measured

- Retrieval quality, which needs the development split.
- Concurrent clients, Linux, macOS and the reference host.
- A cold start, with the files not in the operating system's cache.
- Twice the corpus, which §10.6 asks for.
- Full embedding runs of Mathlib, and of anything with jina. Their times above are estimates from samples.
