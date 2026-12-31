# Lookup

`physrag lookup` finds a declaration by its full name or in words. It shows the best hits from each library in a set order: PhyslibFrontier, then Physlib, then Mathlib. Physlib Alpha is indexed but switched off ([Switching a library off](#switching-a-library-off)). It searches the [dense prototype](dense-prototype.md)'s index, and `physrag dense update` keeps that index current. `physrag mcp` gives agents the same lookup over the Model Context Protocol ([below](#for-agents-mcp)), and `physrag serve` over HTTP ([below](#over-http)). Both come from [ADR 0005](adr/0005-tiered-lookup.md), which is proposed.

## Switching a library off

A library in [config/lookup.yaml](../config/lookup.yaml) with `enabled: false` stays in the index, but no lookup, MCP or HTTP answer shows its declarations, and `physrag quality` leaves out its queries and says how many. Physlib Alpha is off, because agents building on Physlib or PhyslibFrontier can't import it. Set `enabled: true`, or remove the line, to search it again; no rebuild is needed.

## Use

```bash
uv run physrag dense fetch --model bge-small-en-v1.5
uv run physrag dense download --store runs/lookup
uv run physrag lookup "Poisson bracket" --index runs/lookup
uv run physrag lookup ClassicalMechanics.poissonBracket --index runs/lookup
uv run physrag lookup "inner product space" --maths --json --index runs/lookup
```

`dense download` takes the index the scheduled rebuild published ([The published index](#the-published-index)). `physrag dense update --store runs/lookup --source physlib --source mathlib` builds one on this machine instead, which takes about 2 hours from nothing ([Keeping it current](#keeping-it-current)).

`--index` takes a store made by `physrag dense download` or `physrag dense update`, and reads its live index, or an index directory made by `physrag dense index`.

| Option | Meaning |
| --- | --- |
| `--maths` (or `--math`) | The question is mathematics: show Mathlib first. The caller decides; PhysRAG does not guess. |
| `-k N`, `--per-library N` | Hits per library, at most 50. The default, 5, is in the order file. |
| `--json` | Print the answer as JSON, for agents. |
| `--order`, `--config` | The order file and the source registry (defaults: `config/lookup.yaml`, `config/sources.yaml`). |
| `--verify` | Check the index files' digests before searching. |
| `--rerank` | Reorder each library's 10 best hits with a second model ([Re-ranking](#re-ranking)). Off by default. |

The command needs the `dense` extra (`uv sync --extra dense`), as `physrag dense` does.

Against an index of Physlib alone at commit `22985cd1281c`, `physrag lookup "Poisson bracket of two observables" -k 3` printed:

```text
Searched by words: up to 3 hit(s) per library.

Physlib  physlib@22985cd1281c
   1  0.8017  lemma ClassicalMechanics.poissonBracket_position_position  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:309
   2  0.7996  def ClassicalMechanics.poissonBracket  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:88
   3  0.7983  lemma ClassicalMechanics.poissonBracket_eq_of_hasGradientAt  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:94

Physlib Alpha  physlib@22985cd1281c
   1  0.7816  def PhyslibAlpha.ProbabilisticTheory.AlgState.bracket  PhyslibAlpha/ProbabilisticTheory/StarAlgebra/StateUncertainty.lean:93
   2  0.7779  def GaugeBoson.bracketFam  PhyslibAlpha/ClassicalFieldTheory/GaugeTheory/GaugeBoson/AdjointFamily/Bracket.lean:223
   3  0.7740  lemma ClassicalMechanics.CentralForce.poissonBracket_angularMomentumSq_angularMomentumZ  PhyslibAlpha/ClassicalMechanics/CentralForce/AngularMomentum.lean:204

Mathlib  no declarations in this index
```

And `physrag lookup ClassicalMechanics.poissonBracket` printed:

```text
Exact name ClassicalMechanics.poissonBracket, found in 1 library(ies).

Physlib  physlib@22985cd1281c
   1  def ClassicalMechanics.poissonBracket  Physlib/ClassicalMechanics/HamiltonianMechanics/PoissonBracket.lean:88
```

## How a query is answered

- **An exact name answers at once.** If the query, without leading and trailing spaces, is the full name of a declaration, the answer is that declaration, from every library that has it, and nothing else. The model is not loaded.
- **Otherwise, words.** The query is embedded once, and each library's 200 nearest rows are found by exact search. Its hits are the best of those by similarity plus a small boost, 0.01 × ln(1 + n), for a declaration whose name is the namespace of n of the others. A query about a concept finds the declarations about it, and the concept itself gains from them: `LorentzGroup` from `LorentzGroup.boost`, `LorentzGroup.detRep` and the rest. The boost was chosen on the tuning queries ([Measuring quality](#measuring-quality)).
- **`--rerank` reorders the best 10.** With it, a cross-encoder reads the query with each of a library's 10 best hits and scores the pair, and those 10 are shown in the order of its scores. Hits below them keep their places ([Re-ranking](#re-ranking)).
- **Every library is searched,** whatever the others hold, and the groups come in the order. Deciding that a library has no answer would need a score cutoff, and a cutoff needs questions with known answers, which do not exist (ADR 0005).
- **No claim of absence.** A library that the index holds nothing from says "no declarations in this index". A lookup never says a declaration does not exist: the index reads source text, and misses some.

## The order

[config/lookup.yaml](../config/lookup.yaml) sets the order:

| Place | Library | Roots | Source |
| ---: | --- | --- | --- |
| 1 | Physlib | `Physlib` | physlib |
| 2 | Physlib Alpha | `PhyslibAlpha`, `QuantumInfo` | physlib |
| 3 | Mathlib | `Mathlib` | mathlib |

The registry leaves Physlib Alpha's `PhyslibAlpha.Mathematics.TauCeti` folder out of the index: Tau Ceti material, out by the maintainer's decision of 8 December 2026. A source's `exclude` list in [config/sources.yaml](../config/sources.yaml) names such modules, each with everything under it. An index built before a module was excluded still holds its rows; the lookup does not serve them, and the next update rebuilds without them.

It also names the library a mathematics question puts first, `mathlib`, and the hits per library, 5. Each lookup reads it with the strict reader the registry uses, checks it against [its schema](../src/physrag/lookup/lookup.schema.json), and checks it against the registry:
- library IDs are unique;
- every root it names is a root of that source in the registry;
- every root of every enabled source is in exactly one library, so nothing indexed is left out.

A lookup also checks that every row of the index falls under some library's root. An index built from a different registry is refused, not half-searched.

## Keeping it current

`physrag dense update` keeps a store's live index current (ADR 0005, decision 4). It embeds with bge-small-en-v1.5, which the maintainer chose on 5 December 2026, unless `--model` names another model.

```bash
uv run physrag dense update --store runs/lookup --source physlib --source mathlib --report runs/update.json
uv run physrag dense rollback --store runs/lookup
```

An update runs in five steps:
1. **Check.** Each source's tracked ref, or the commit `--at` pins, is resolved to a commit. If the live index holds the whole of those sources at those commits, with the same roots, exclusions, model, extraction and token limit, and holds the declarations' texts, the update stops there: "Up to date".
2. **Rebuild.** Otherwise every declaration is read again from source text. A text the live index already holds, found by the SHA-256 of the text, gets its vector copied; only the rest are embedded. Vectors are copied only from an index made with the same model, representation and token limit.
3. **Check the new index.** It is written beside the live one, opened with every file's digest checked, and checked against the lookup order: every row must fall in some library.
4. **Switch.** `current.json` names the live index and the one before it. It is replaced in one step, so a reader sees the old index or the new one, never a mix. An update that stops early, or a new index that fails its check, leaves the live index as it was.
5. **Prune.** `--keep 2`, the default, keeps the previous index, so `physrag dense rollback` can switch back to it. `--keep 1` keeps only the live one.

A store looks like this:

```text
runs/lookup/
  current.json              {"schema_version": 1, "current": ..., "previous": ...}
  20261205T193000123456Z/   an index, named for the moment it was made (UTC)
  20261206T041700654321Z/
```

`physrag lookup --index` and `physrag dense search --index` read a store's live index.

Only one update runs at a time. An update holds `update.lock` while it runs. A lock left by an update that was killed must be deleted by hand, once no update is running.

**An update gives the same index as a clean build.** With one text per model call, the default, each text's vector does not depend on the others. So an update writes the same files as a clean build of the same commits. The tests check this on a small corpus (`tests/unit/test_dense_update.py`). On all of Physlib, the prototype found batches of 32 gave byte-identical vectors too ([docs/dense-prototype.md](dense-prototype.md#measurements)).

`--report` writes the outcome as JSON: `status` (`current` or `updated`), the live `index`, each source's `commits` now and `before`, `count`, `embedded`, `reused`, the indexes `pruned`, and `seconds`.

### The scheduled rebuild

[.github/workflows/rebuild.yml](../.github/workflows/rebuild.yml) runs the update on GitHub every six hours, at 04:17, 10:17, 16:17 and 22:17 UTC, and on demand from the Actions tab. GitHub may start a scheduled run late: in December 2026 the daily run often started some seven hours after its time.
- **Sources:** PhyslibFrontier at its newest commit, from its GitHub mirror, and Physlib and Mathlib at the commits Frontier's `lake-manifest.json` pins. Those are the commits a Frontier build compiles against, so a hit never names a declaration that build lacks ([ADR 0008](adr/0008-frontier-and-its-pins.md), changing [ADR 0006](adr/0006-mathlib-at-physlib-pin.md)). Physlib and Mathlib lag their newest commits by however far Frontier's pins lag. `physrag sources resolve` reads the pins, and the run's summary shows all three commits. A run started by hand can name other sources from the registry, read at their tracked refs.
- **Following Frontier:** [.github/workflows/watch-frontier.yml](../.github/workflows/watch-frontier.yml) checks every 5 minutes whether Frontier's mirror has a newer commit than the newest published index was built from, and if so starts the rebuild. Every merged Frontier change moves that commit, including a version bump that moves its Physlib and Mathlib pins, so PhysRAG follows a change within about 5 to 10 minutes plus the rebuild. GitHub's schedule drops most runs, so the watcher doesn't rely on it: one run loops for about 5.5 hours, then starts the next itself, and an hourly schedule only restarts the loop if a run was lost. It waits while a rebuild is queued or running, and until the newest index is an hour old (ADR 0009, decision 5), so at most one index is published an hour and a download has time to finish before its release is removed. It starts at most one rebuild per Frontier commit. Cancelling a run stops the loop until the schedule restarts it; disabling the workflow stops it for good.
- **Storage:** the store is kept in the Actions cache between runs, one cache entry per run that made a new index. The run keeps one index (`--keep 1`). Older entries stay in the cache until GitHub evicts them: by default, after 7 days unused or once the repository's caches pass 10 GB.
- **Publish:** a run on the default branch that makes a new index publishes it as a GitHub release ([The published index](#the-published-index)). The run also keeps the packaged files as the artifact `lookup-release` for 3 days.
- **Report:** the run's summary shows the update report, and the release it published.
- **Controls:** the rebuild job's token can only read the repository. Only the publish job's token can write, to make and remove releases, and that job runs no PhysRAG code. No job uses secrets. Nothing from the indexed repositories is checked out or run (threats T15, T21, T25).

The first two runs:

| Run | Physlib | Mathlib | Rows | Embedded | Reused | Time |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 6 December 2026 | `22985cd1281c` | `6a02f40b222c` | 292,281 | 292,281 | 0 | 7,241.9 s |
| 7 December 2026 | `d0fd66544a9d` | `28bb8e1a7a56` | 292,569 | 340 | 292,229 | 29.9 s |

The first run built the index from nothing in about 2 hours, well inside the 340-minute stop. By the second, both libraries had moved on, and the update embedded only the 340 texts the first index lacked. Each run uploaded `lookup-index`, 428 MB.

Its limits:
- **Scheduled runs start late.** GitHub started these two at 13:31 and 15:24 UTC, not 04:17.
- **GitHub turns off scheduled workflows** in a public repository after 60 days without activity in it.

The first index with PhyslibFrontier, from a run started by hand on 30 December 2026 at 23:04 UTC, after ADR 0008's change was merged ([run 52858639399](https://github.com/Sudo-RR/PhysRAG/actions/runs/52858639399), release `index-20261230T230604196572Z`):

| Source | Commit | Declarations |
| --- | --- | ---: |
| PhyslibFrontier | `2b792888b9a7`, its newest | 6,892 |
| Physlib | `936d36f9f48a`, Frontier's pin (was `cd4d4e0bf505`, Physlib's newest) | 30,813 |
| Mathlib | `58f6e1abecd1`, Frontier's pin, unchanged | 251,366 |

289,071 rows: 7,287 embedded, 281,784 reused, in 1,318.4 s; the release is 1,173.6 MB, with Qwen's vectors.

### The published index

There is no hosted lookup. A run of the scheduled rebuild on the default branch that makes a new index publishes it as a release of this repository, tagged `index-NAME` after the index (ADR 0005, decision 4). Each user downloads it, once and again after each change, and runs `physrag lookup`, `mcp` or `serve` on their own machine.

Since ADR 0009 (accepted 31 December 2026), the same index is also committed to the Hugging Face dataset [RithwikR/physrag-index](https://huggingface.co/datasets/RithwikR/physrag-index): one commit per index, tagged `index-NAME`, `main` the newest. GitHub releases continue alongside it for at least 4 weeks.

```bash
uv run physrag dense download --store runs/lookup
uv run physrag dense download --store runs/lookup --revision index-20261209T041700123456Z
uv run physrag dense download --store runs/lookup --release index-20261209T041700123456Z
```

`physrag dense download` reads the dataset first: its `main`, or the branch, tag or full commit SHA `--revision` names, resolved to one full commit SHA, whose `index-NAME` tag names the index. Every file comes from that commit, and the steps below check it the same way. If the dataset has no index and no `--revision` was given, it says so and reads GitHub releases instead; with `--revision` it doesn't fall back. `--release TAG` reads that GitHub release only, and `--dataset ''` reads only GitHub releases.

The rebuild's `publish-hf` job commits the index under the same conditions as the release. It has no stored token: the locked `hf` client exchanges the job's GitHub identity token for a Hugging Face token that lasts an hour and can write only to that dataset, whose Trusted Publisher names this repository, `main` and `rebuild.yml`. The commit also writes the dataset card from [docs/huggingface/index-card.md](huggingface/index-card.md). Three more things the rebuild does on the dataset, each instead of a rebuild (ADR 0009, decisions 6 to 8):
- **Publish an index already made, or roll back:** started by hand with `publish_index` set to an `index-NAME` tag, its `republish-hf` job takes that index's files from its GitHub release, or, if the release is gone, from the dataset's earlier commit with that tag. It checks every file against the manifest, commits them to `main` and moves the tag onto the new commit. Hugging Face copies files it already holds without uploading them again.
- **A daily check** (`health-hf`): at 03:41 UTC, or by hand with `maintain`, and started by the watcher after 05:00 if neither ran that day. It downloads the dataset's `main` with `--revision main`, so with no fallback, checks every file, and fails if the index is over a day old while Frontier has moved. It then scores `physrag quality` on the known-answer queries twice, with the ranked lookup and with `--combined`, and fails if the ranked lookup's mean reciprocal rank is lower, since the trees were trained on the index of 28 December 2026. A failed run is how the maintainer hears of it.
- **A stable tag and a monthly squash** (`stable-hf`): after the check passes, it tags that commit `stable-YYYYMMDD`. On the 1st of the month, if no newer index came out meanwhile, it squashes the dataset's history to one commit and moves the newest `index-NAME` tag and that day's stable tag onto it. Older tags may then stop working, as the card says. The trees' card is [docs/huggingface/trees-card.md](huggingface/trees-card.md), for [RithwikR/physrag-ranked-trees](https://huggingface.co/RithwikR/physrag-ranked-trees).

`physrag dense download` makes the newest published index a store's live index, or the release `--release` names. It runs in four steps:
1. **Find.** It reads the repository's releases from the GitHub API, without a token, and takes the newest published release tagged `index-NAME`. Drafts and pre-releases are skipped, and so is any asset not served from the repository's own releases.
2. **Check the manifest.** It downloads `manifest.json` and checks that it describes a dense index this version reads, that it names only index files, each with a SHA-256 and each in the release, and that it matches its own digest. If the store's live index has the same digest, it stops there: "Up to date". Only the release list and the manifest are read.
3. **Download.** Each file goes into a `.partial` directory beside the live index. A download stops as soon as it passes the size the release lists, and a file is kept only if its size and SHA-256 match. No file may pass 2 GiB, and no index 4 GiB.
4. **Check and switch.** As in an update, the index is opened with every digest checked, its model must be one this version pins, and every row must fit the lookup order. Then `current.json` names it, and `--keep`, 2 by default, prunes older indexes.

A download that fails at any step removes its partial directory and leaves the live index as it was. `--repository OWNER/NAME` reads another repository's releases, such as a fork's.

How a run publishes:
- **Package.** After an update makes a new index, `physrag dense package` checks it as a download will: digests, model and lookup order. It writes the files, the tag and the release notes to a new directory. The notes give the row count, the model, the manifest's digest, and each source's repository, commit and licence from the registry. An index with a source the registry lacks is not packaged, since the licence of its texts is not known.
- **On since 29 December 2026.** Publishing runs only while the repository variable `PUBLISH_INDEX` is `true` (Settings → Secrets and variables → Actions → Variables). Nothing irreversible may depend on a Proposed ADR ([docs/adr/README.md](adr/README.md)), so it waited until the maintainer accepted ADR 0005, on 29 December 2026. Unsetting it stops publishing without a change to the code.
- **Publish.** A second job, `publish`, makes the release from those files, tagged at the commit the run built from. It is the only job whose token can write (`contents: write`), and it runs only after the rebuild job made a new index on the default branch. It checks out nothing and runs no PhysRAG code or dependencies: it checks the tag against the naming pattern and the files against the index's file names, then runs the runner's `gh`. An upload that fails leaves at most a draft, which downloads skip. Releases are not marked as the repository's latest.
- **Keep.** The job then removes every `index-*` release but the 2 newest: the one in use, and the one before it to go back to. [ADR 0006](adr/0006-mathlib-at-physlib-pin.md) chose this, in place of the 30 days SPECIFICATION §8.3 proposes. An index of Physlib and Mathlib built on 8 December 2026 is 546 MB, 428 MB of it vectors.

Its limits:
- **Not signed.** A download shows that the files are the ones the manifest names and that they were served from the repository's releases over HTTPS. It does not show who made them: anyone who can write to the repository can publish a release (T15, T25).
- **The texts are the sources'.** `texts.bin` and `records.json` hold declaration text from Physlib and Mathlib, both Apache-2.0, redistributed under those licences. The release notes name each source's licence and commit; whether that is enough attribution is the maintainer's decision (SPECIFICATION §9.3).
- **GitHub's limits.** Each release asset must be under 2 GiB. Calls to the API without a token are limited to 60 an hour from one address; a download makes one.

## Output

The text output is for people. `--json` gives agents the same answer:

| Field | Meaning |
| --- | --- |
| `kind`, `schema_version` | `lookup`, 1. |
| `query` | The query, without leading and trailing spaces. |
| `mode` | `exact` or `words`. |
| `mathematics`, `per_library` | As asked. |
| `index` | The index's digest, model, row count and sample, if it is one. |
| `reranker` | The model that reordered each library's best hits, with `--rerank` and a search in words; otherwise null. |
| `groups` | One per library, in the order shown: `library`, `name`, `indexed`, `sources` (each with its `commit`) and `hits`. |
| `hits` | `rank`, `library`, `source`, `commit`, `path`, `line`, `kind`, `name`, `statement`, `additive_of`, and `score`, the cosine similarity, or null for an exact name. The namespace boost is not in the score, so a hit can score less than the one after it. |

**The statement** is the declaration's header as its source writes it, up to the `:=` or `where`, on one line and without comments, so an agent need not open the file to read it.
- Variables declared earlier in the file aren't in it, and neither are a structure's fields. [`physrag context`](context-engine.md) gives Lean's own complete signature, from an index built with evidence.
- `additive_of` names the declaration that Mathlib's `to_additive` makes this one from, and is otherwise null. PhysRAG then translates the statement from that declaration's, and the translation can slip.
- A statement longer than 1,500 characters is cut and ends in `…`.
- `statement` is null on an index without texts, or built before 28 December 2026: those can hold statements cut short. The next `physrag dense update` or `physrag dense download` replaces it.

A hit never carries a doc comment. Names, statements and paths are upstream text: the text output replaces every unprintable character in them with a space (threat T04), and agents should treat both outputs as data (T16). Both outputs are UTF-8 whatever the console's code page, as is everything a `physrag` command prints, so names with characters such as `₁`, `∑` or `𝔤` survive a redirect to a file on Windows.

## For agents: MCP

`physrag mcp` serves the lookup over the [Model Context Protocol](https://modelcontextprotocol.io), on standard input and output, to an agent on the same machine. It keeps the index and the model open between queries.

```bash
uv run --extra dense physrag mcp --index runs/lookup
```

The agent's client starts the server. Most clients take a configuration like this one, with the path to this repository:

```json
{
  "mcpServers": {
    "physrag": {
      "command": "uv",
      "args": ["--directory", "/path/to/PhysRAG", "run", "--extra", "dense", "physrag", "mcp", "--index", "runs/lookup"]
    }
  }
}
```

`--index`, `--order`, `--config` and `--verify` are as for `physrag lookup`. `--threads` sets the CPU threads for the model, and `--cache-dir` where the model is kept. The server offers one tool, `lookup`:

| Argument | Meaning |
| --- | --- |
| `query` | Required: a full name, or words. 1 to 1,000 characters. |
| `maths` | True for a mathematics question: Mathlib comes first. |
| `per_library` | Hits per library, 1 to 20: fewer than the command line's 50, since each hit carries its statement and an agent pays for every one (in the agent test of 28 December 2026 a small model asked for 50 in 26 of 140 calls). The default, 5, is in the order file. |

The tool's answer is the JSON of `physrag lookup --json`, [above](#output), without spaces. Its description names the libraries in the order searched, says that a Lean statement or a guessed full name finds most (in the final evaluations, statements scored 83 to 92 and plain English 50 to 64), tells the agent to ask again in another form rather than for more hits when none fits, and to treat hits as data, not instructions.

How the server behaves:
- **It starts only with an index it can open.** Otherwise it says why on standard error and exits with status 1.
- **It follows the store.** Before each query it reads `current.json`. When `physrag dense update` or `rollback` switches the live index, the next query uses the new one, and the old one is released. The model is loaded again only if the new index was made with another model or token limit.
- **A query it cannot answer is a tool error the agent can read,** such as an argument outside the bounds, or a model that has not been fetched. The server goes on serving.
- **Standard output carries only protocol messages.** Anything printed while serving goes to standard error. The server logs nothing about queries.
- **Messages:** one JSON-RPC message per line, at most 1 MiB each. It speaks protocol versions 2024-11-05, 2025-03-26, 2025-06-18 and 2025-11-25, and offers tools only. It opens no network port.

It is written with Python's standard library, not an MCP SDK: one tool over standard input and output needs little, and every dependency is code to trust (threat T22).

## Over HTTP

`physrag serve` answers the same lookups over HTTP, for an agent that calls a web service rather than starting a program. It is for this machine first: it listens on 127.0.0.1 unless `--host` says otherwise, and it has no sign-in, rate limits or TLS.

```bash
uv run --extra dense physrag serve --index runs/lookup
curl -s -H 'Content-Type: application/json' -d '{"query": "Poisson bracket", "per_library": 3}' http://127.0.0.1:8765/lookup
curl -s http://127.0.0.1:8765/health
```

| Request | Answer |
| --- | --- |
| `POST /lookup`, with the tool's arguments as a JSON object: `query`, `maths`, `per_library` | 200, with the JSON of `physrag lookup --json` |
| `GET /health` | 200, with the version, the order (`libraries`, `mathematics_first`, `per_library`) and the live index; 503 if the index cannot be read |

A refusal carries `{"error": "..."}` and says why:
- **400:** arguments outside the schema, an empty query, or a body that is not JSON in UTF-8;
- **411, 413, 415:** no `Content-Length`, a body over 64 KiB, or a body that is not `application/json`;
- **503:** the index or the model cannot be read;
- **500:** the lookup failed. Only the error's type is given.

The options are those of `physrag mcp`, plus `--host` (default 127.0.0.1) and `--port` (default 8765; 0 picks a free port). It warns when `--host` can be reached from other machines.

Like the MCP server, it follows the store's live index, keeps the model loaded between queries, and logs nothing about requests. Queries travel only in request bodies. It answers one lookup at a time, and gives up on a client that sends nothing for 30 seconds.

## Limits

- **Declarations from source text.** As in baseline A, declarations made by macros, `variable` binders or most attributes are missing, and names come from `namespace` blocks, not elaboration. Mathlib's `@[to_additive]` declarations, such as `add_comm`, are named from the text by Mathlib's rules, and kept only if another file uses the name: 4,421 of 15,341 at Mathlib `e97ceade1435` ([details](dense-prototype.md#additive-declarations)). Extraction from elaborated environments is deferred (ADR 0005, decision 3).
- **Quality is measured on one author's queries.** [Measuring quality](#measuring-quality) below counts how often 70 known answers come first. That measures this set only, not the lookup in general.
- **Bounds:** a query of at most 1,000 characters, and at most 50 hits per library. With `--rerank`, at most 10 pairs per library are scored, each cut to 512 tokens (T17).
- **`physrag lookup` answers one query per run,** and pays each time to start Python, open the index and, for words, load the model. `physrag mcp` pays once.

## Measuring quality

```bash
uv run physrag quality --index runs/lookup
uv run physrag quality --index runs/lookup --json
```

`physrag quality` runs every query of [benchmarks/known-answers.yaml](../benchmarks/known-answers.yaml) and records where the first accepted answer ranks in its library's group, in the first 10 hits. It takes the options of `physrag serve`, plus `--queries` for another file.

**The set.** On 8 December 2026 the maintainer asked for a way to tell whether a change to the ranking helps. This set is that way. It is not the evaluation program that ADR 0005 dropped:
- **One author.** Claude (an agent) wrote all 70 queries: 38 in mathematics, with `maths` set, answered from Mathlib, and 32 in physics, answered from Physlib (26) and Physlib Alpha (6). Each query lists every declaration that would satisfy it, and each answer was checked by reading its declaration in the Lean source. The figures describe this set, not the lookup in general.
- **Held out.** A query is held out from tuning when the first byte of SHA-256 of its ID is odd: 28 queries, fixed before any measurement. The text report lists each tuning query's rank, and only the held-out totals. A change to the ranking should be judged on the held-out totals.
- **Known gaps stay in.** Nine queries, 6 of them tuning queries, are answered only by declarations made by Mathlib's `@[to_additive]`, such as `add_comm` and `norm_add_le`. An index built before those declarations were extracted does not have them, and there they count as misses. The index the scheduled rebuild now makes has them ([On the current index](#on-the-current-index)).
- **Changing an answer** needs a reason in the pull request. One has changed since the first run: `ContractingWith.exists_fixedPoint`, whose docstring calls it the Banach fixed-point theorem, was added to the tuning query `banach-fixed-point`.

**Baseline.** The index of 7 December 2026 (Physlib at `d0fd66544a9d`, Mathlib at `28bb8e1a7a56`, 292,569 declarations, bge-small-en-v1.5), measured on 8 December 2026:

| Queries | First | In the top 5 | In the top 10 | Mean reciprocal rank |
| --- | ---: | ---: | ---: | ---: |
| Tuning (42) | 16 | 29 | 32 | 0.534 |
| Held out (28) | 11 | 20 | 22 | 0.512 |
| All (70) | 27 | 49 | 54 | 0.525 |

What the tuning queries show:
- **Missing declarations.** All 6 tuning queries answered only by `@[to_additive]` declarations miss, for example `zero-add` and `swap-double-sum`.
- **Everyday theorems ranked low.** `Matrix.det_mul` is not in Mathlib's first 10 hits for "determinant of a product of two matrices is the product of the determinants", and `LorentzGroup` is not in Physlib's for "the Lorentz group of matrices preserving the Minkowski metric". Hits about the same objects come first.
- **Nameless hits.** 17,887 rows of the index have no name: anonymous instances, and 5 declarations the reader misparsed. One is the first hit for `sub-self`.

**Changes measured.** Each change to the ranking is measured on the same index before and after, the held-out totals included.

*Namespace boost* (8 December 2026). On an index of Physlib at `22985cd1281c` and Mathlib at `e97ceade1435`, built with the extraction of 8 December (292,273 declarations, bge-small-en-v1.5). The boost was tried at 0.005, 0.01, 0.02 and 0.04 on the tuning queries, and 0.01 was best. The held-out totals were then measured once, for this and for one other candidate (below).

| Queries | Without: first / top 5 / top 10 | MRR | With: first / top 5 / top 10 | MRR |
| --- | ---: | ---: | ---: | ---: |
| Tuning (42) | 16 / 29 / 32 | 0.534 | 17 / 32 / 34 | 0.574 |
| Held out (28) | 11 / 20 / 22 | 0.512 | 12 / 20 / 22 | 0.535 |
| All (70) | 27 / 49 / 54 | 0.525 | 29 / 52 / 56 | 0.558 |

Tuning queries that moved: `lorentz-group` and `ckm-matrix` from below 10 to first, `higgs-potential` from 7 to 2; `integration-by-parts`, `lagrange-subgroup-order` and `wick-theorem` each lost one place. Other ideas were dropped:
- embedding the query without the model's search prefix, and fusing the ranks with a lexical (BM25) score over name words, both worse on the tuning queries;
- the same fusion after mapping query words to Mathlib's name parts ("minus" to `sub`, "nonnegative" to `nonneg`) through a hand-written dictionary, on top of the boost, with the lexical ranks at half weight. Measured on an index of the same commits that also has Mathlib's `@[to_additive]` declarations, it was better than the boost alone on the tuning queries (19 / 34 / 35, MRR 0.601, against 17 / 32 / 35, MRR 0.578) but worse on the held-out ones (11 / 18 / 23, MRR 0.512, against 12 / 21 / 23, MRR 0.542). The dictionary was written after reading the tuning misses, so it fitted them.

### Query sets

```bash
uv run physrag quality-sets --index runs/lookup
uv run physrag quality --index runs/lookup --queries benchmarks/query-sets/mathlib-100.yaml
```

The known-answer set above is small, and one author wrote it. [benchmarks/query-sets](../benchmarks/query-sets) holds 1,756 more queries, written by other people. They are in the same format, so `physrag quality --queries` runs each file. `physrag quality-sets` builds them from Mathlib's and Physlib's own files, read from Git objects at the commits the index was built from:

| File | Read from | Each query | Its answers | Queries |
| --- | --- | --- | --- | ---: |
| `mathlib-100.yaml` | Mathlib's `docs/100.yaml`: Freek Wiedijk's list of 100 theorems | A theorem's title | The declarations listed for it | 66 |
| `mathlib-1000.yaml` | `docs/1000.yaml`: the 1000+ theorems project | A theorem's title | The declarations listed for it | 204 |
| `mathlib-undergrad.yaml` | `docs/undergrad.yaml`: an undergraduate curriculum | A topic's name | The declaration given for it | 392 |
| `mathlib-overview.yaml` | `docs/overview.yaml`: Mathlib's overview | A topic's name | The declaration given for it | 488 |
| `physlib-api-maps.yaml` | Physlib's 45 `API-map.md` files | A passage of a Content section that ends in citations of Lean references, such as `[2][3]` | The declarations those references name | 606 |

**The rules.** They are proposed: a maintainer freezes them ([benchmarks/README.md](../benchmarks/README.md)).
- An answer counts only if the index holds it. A query with none is left out.
- A query keeps the answers of one library: the library of its first answer that the index holds.
- An API map names declarations by their last parts, such as `boost`. Every declaration of the cited file whose name is that part, or ends in `.` and that part, is an answer.
- A passage of fewer than 3 words, a query of more than 1,000 characters and a query with a control character are left out. A query keeps at most 20 answers.
- The same passage found twice in one map is one query, with the answers of both.
- Each file's header says what it was read from, at which commit, from which index, and how many queries were left out or changed, and why.
- Half the queries are held out, by the rule of [known-answers.yaml](../benchmarks/known-answers.yaml).

**How they differ from the known-answer set.**
- **Others wrote them.** Mathlib's maintainers keep its lists, and its CI checks that the declarations they name exist. Physlib's contributors write its API maps. Physlib's repository has an agent skill for writing them, so some may have been written with an AI model's help.
- **They are not an agent's questions.** Mathlib's queries are short titles and topic names, such as "Pythagorean Theorem" and "kernel of a linear map". A Physlib passage describes the declarations it cites, often in words close to their docstrings, which the index embeds. That set measures how well a description finds what it describes.
- **They were built from one index.** The committed files were built on 8 December 2026 from an index at Physlib `22985cd1281c` and Mathlib `e97ceade1435`, read by an extraction that includes Mathlib's `@[to_additive]` declarations. On an index without them, 5 Mathlib queries lose all their answers and count as misses. A rebuild changes what is measured, so build them again only in a pull request of its own.
- **The words are theirs.** The files quote Mathlib's and Physlib's text, under the Apache License 2.0. Each file's header names its source and commit.

**Baseline.** Measured on 8 December 2026, before the namespace boost, on an index of the same commits read without Mathlib's `@[to_additive]` declarations: Physlib `22985cd1281c` and Mathlib `e97ceade1435`, 292,273 declarations, bge-small-en-v1.5. On it, an answer that only such a declaration gives counts as a miss.

| File | Queries | First | In the top 5 | In the top 10 | Mean reciprocal rank | Held out | Their mean reciprocal rank |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `mathlib-100.yaml` | 66 | 17 | 33 | 42 | 0.379 | 29 | 0.404 |
| `mathlib-1000.yaml` | 204 | 73 | 124 | 145 | 0.461 | 103 | 0.480 |
| `mathlib-undergrad.yaml` | 392 | 89 | 153 | 186 | 0.300 | 202 | 0.315 |
| `mathlib-overview.yaml` | 488 | 155 | 268 | 306 | 0.413 | 253 | 0.422 |
| `physlib-api-maps.yaml` | 606 | 293 | 437 | 467 | 0.585 | 279 | 0.571 |
| All | 1,756 | 627 | 1,015 | 1,146 | 0.451 | 866 | 0.452 |

What they show:
- **A third are missed.** For 610 queries, no answer is in the first 10 hits. Reordering those 10 cannot find them.
- **Topic names are hardest.** Only 89 of the curriculum's 392 topic names, such as "bases" and "kernel of a linear map", find their declaration first.
- **The Physlib set is the easiest,** probably because its passages describe their declarations in words close to the docstrings the index embeds.

## Combined search

`--combined` gives the lookup's best answers. It searches each library by keyword as well as by meaning, with a plain-English description of most of Mathlib's declarations, joins the two, and reorders the best 30 with the reranker of [Re-ranking](#re-ranking). `physrag lookup`, `physrag mcp`, `physrag serve` and `physrag quality` take it. It is off by default and can't be given with `--rerank`.

```bash
uv run physrag dense fetch --model gte-reranker-modernbert-base --model mathlib-descriptions
uv run physrag mcp --combined --index runs/lookup
```

- **How it works.** The keyword search is BM25 (SQLite's FTS5) over the texts the index holds, split into words and symbols, with a name counting three times. The best 50 of each search are joined by reciprocal rank fusion. A hit's score is still its cosine similarity. An exact name is answered as before.
- **Descriptions.** Most of Mathlib has no doc comment. [LeanSearch v2's authors](https://huggingface.co/datasets/FrenzyMath/lsv2-mathlib-v4.28.0-rc1-jsonl) published a description of each declaration (Apache-2.0), written by a language model. The keyword search and the reranker read them before a declaration's text. They are joined by full name and cover about 80% of Mathlib's rows. They were written for Mathlib v4.28.0-rc1, so one can be out of date. They are never returned, and Physlib has none: its own doc comments are read as before. An index with no Mathlib rows doesn't need them.
- **Cost.** Up to 30 model runs a library, three times `--rerank`'s, at about 0.2 seconds each on a GitHub runner, and slower on a laptop. The keyword index is made in memory whenever an index is opened, so prefer `mcp` or `serve`, which keep it, to repeated `physrag lookup` commands.

**Main result, 27 December 2026.** [LeanExplore Bench](https://arxiv.org/abs/2612.00494), a public benchmark of Lean search engines, on its 640 development queries about Mathlib. The score is out of 100 (MRR@10, the mean of four kinds of query).

| System | Score |
| --- | ---: |
| Lean Finder | 84.2 |
| LeanSearch | 73.7 |
| Octo Search | 68.8 |
| PhysRAG, `--combined` | **66.0** |
| PhysRAG, `--combined` without descriptions, 50 re-ranked | 52.7 |
| PhysRAG, `--combined` without descriptions | 51.8 |
| LeanExplore | 50.6 |
| PhysRAG, `--rerank` | 45.2 |
| PhysRAG, default | 36.2 |
| BM25 | 31.7 |

- **The descriptions** passed a mark set beforehand: +12.9 with 50 re-ranked and the descriptions searched by meaning (95% interval 9.9 to 15.8). Searching them by keyword instead scored as well with 20 re-ranked, 64.7, and needs no vectors.
- **30 are re-ranked** by a rule set beforehand: 20 scored 64.7, 30 scored 66.0 (+1.4, 95% interval 0.3 to 2.6), 40 scored 66.0 and 50 scored 65.9. A right answer is in the first 10 for 78.9% of queries, against 76.6% with 20 ([plan and result](../experiments/leanexplore-bench/README.md#seventh-round-reranking-more-than-20)).
- **Not confirmed on the test split.** The changes were chosen on these same queries.
- **On other queries,** 267 about Mathlib, Physlib and PhyslibFrontier that chose none of this, it scored 66.4 with 20 re-ranked, and 64.9 without descriptions. The Writer's `find_declaration`, a keyword search with no model, scores 56.4 ([comparison](../experiments/writer-comparison/README.md)).
- PhysRAG's own hits weren't graded for extra right answers, as the hosted engines' were, so its scores are lower bounds.
- Physlib isn't in the benchmark, and `--combined` hasn't been measured on PhysRAG's frozen query sets.

The plan, every hit and the limits are in [experiments/leanexplore-bench](../experiments/leanexplore-bench/README.md).

## Ranked lookup, the default once fetched

The ranked lookup chooses and orders each library's candidates with small decision trees
([experiments/ranked-lookup](../experiments/ranked-lookup/README.md), [ADR 0007](adr/0007-ranked-lookup.md)). It does what
`--combined` does, and more. With no search option, `physrag lookup`, `mcp`, `serve` and `quality` use it as soon as its
trees are fetched and the live index holds Qwen's vectors, which every published index has from 30 December 2026:

```bash
uv run physrag dense fetch --model bge-small-en-v1.5 --model qwen3-embedding-0.6b \
  --model gte-reranker-modernbert-base --model mathlib-descriptions --model ranked-trees
uv run physrag dense download --store runs/lookup
uv run physrag lookup --index runs/lookup "conjugate transpose of a block matrix"
```

Without the trees, a lookup is the plain search by meaning, as before. With the trees but an older index, it is the plain
search too, and says so. `--plain`, `--rerank` and `--combined` choose those searches instead, and `--ranked DIR` reads
other trees from `DIR`.

- **Candidates** from four searches: by meaning, by keyword, their fusion as `--combined` makes it, and, if the index holds its
  vectors, by meaning with **Qwen3-Embedding-0.6B** over each declaration's description and text.
- **Signals** of each candidate: where each search put it, its scores, words it shares with the query, how often its name is used
  in the sources, order-aware matches of the query with its statement and its name, and the form of the query.
- **Trees:** the first choose 30 for the reranker; the second order them, with the reranker's scores as well. They are
  published as the Hugging Face model `RithwikR/physrag-ranked-trees` (first as the release `trees-20261230`, the same three files) and pinned to its commit, file by file, in `src/physrag/dense/models.py` as `ranked-trees`.
- **Index files:** every index counts how often each name is used (`uses.npy`). The six-hourly rebuild, and
  `physrag dense update --large`, also keep Qwen's float16 vector of each text (`large-vectors.npy`, `large-digests.npy`, about
  550 MB for Mathlib and Physlib). The model runs one text at a time, at about 4 texts a second on a GitHub runner, so an
  update from nothing is slow; `--large-seed` copies vectors made elsewhere, by the digest of their text, and later updates
  embed only new texts. The vectors are memory-mapped, so other searches do not load them.
- **Results** (strict MRR@10, final evaluations of 30 December 2026): on 1,000 unseen Mathlib queries 67.7 against
  `--combined`'s 60.7; on 932 Physlib queries 76.6 against 70.9; on LeanExplore Bench's test split 71.4 against 63.8
  ([log](../experiments/EXPERIMENT-LOG.md)).
- **Cost:** 18.8 s median a query on a 4-CPU runner, against 17.7 for `--combined`; up to 5.2 GB of memory, against about 1 GB;
  about 1.8 GB of models.

## Re-ranking

`--rerank` reorders each library's 10 best hits with a cross-encoder: a model that reads the query and a declaration's text together and scores how well they match. `physrag lookup`, `physrag mcp`, `physrag serve` and `physrag quality` take it. It is off by default: it is slower, and it needs a 599 MB model.

```bash
uv run physrag dense fetch --model gte-reranker-modernbert-base
uv run physrag dense update --store runs/lookup --source physlib --source mathlib
uv run physrag lookup "Poisson bracket" --rerank --index runs/lookup
```

- **The model.** [gte-reranker-modernbert-base](https://huggingface.co/Alibaba-NLP/gte-reranker-modernbert-base), Apache-2.0, pinned as the embedding models are: revision `f7481e605550`, and the size and SHA-256 of its full-precision ONNX graph (598,803,940 bytes) and its `tokenizer.json` (T25). It runs on ONNX Runtime's CPU provider, one pair at a time. A pair longer than 512 tokens loses tokens from the longer of the two first, usually the declaration's text.
- **What it reads.** The text the index embedded for each declaration: its kind and name, the name's words, its module, its doc comment and its statement ([representation v1](dense-prototype.md#how-it-works)). An index now keeps these texts, and each is checked against its SHA-256 when it is read. An index built before then has none, and `--rerank` refuses it; the next `physrag dense update` adds them and copies every vector, which took 21 seconds for 292,273 declarations. The texts add 80 MB to an index of 490 MB.
- **What changes.** A library's 10 best hits after the namespace boost are put in the order of the reranker's scores; of two equal scores, the earlier hit stays first. Hits below the 10th keep their places, and every hit keeps its cosine similarity as its score. The answer names the model in `reranker`. An exact name is never re-ranked, and loads no model.
- **Cost.** On the laptop of [Measurements](#measurements), with three libraries holding declarations, `--rerank` took 7.4 to 13.6 seconds a query in the runs below, the model's load included; the two slowest shared the laptop with test runs. The 70 known-answer queries took 602 seconds with it and 5 seconds without it. That suits an agent that asks a few questions, not a person typing.

**Measured** on 8 December 2026, with the boost on in both columns, on the index of the [namespace boost](#measuring-quality)'s measurements: Physlib at `22985cd1281c` and Mathlib at `e97ceade1435`, 292,273 declarations, bge-small-en-v1.5. That index was read before Mathlib's `@[to_additive]` declarations were extracted, so it lacks them. The index the scheduled rebuild now makes has them: see [below](#on-the-current-index).

**The 70 known-answer queries.**

| Queries | Boost alone: first / top 5 / top 10 | MRR | Re-ranked: first / top 5 / top 10 | MRR |
| --- | ---: | ---: | ---: | ---: |
| Tuning (42) | 17 / 32 / 34 | 0.574 | 23 / 31 / 34 | 0.641 |
| Held out (28) | 12 / 20 / 22 | 0.535 | 12 / 20 / 22 | 0.556 |
| All (70) | 29 / 52 / 56 | 0.558 | 35 / 51 / 56 | 0.607 |

Tuning queries that moved: 11 rose, among them `lagrange-subgroup-order` from 9 to first and `derivative-of-sine` from 5 to first; 7 fell, most of all `higgs-potential` from 2 to 9 and `integration-by-parts` from 2 to 8. The top 10 cannot change: only its order does.

**The query sets** of [Query sets](#query-sets): 1,756 queries, 866 of them held out. They were built from an index that has Mathlib's `@[to_additive]` declarations, so on this one an answer that only such a declaration gives counts as a miss in both columns. The boost alone does better here than the [baseline](#query-sets) above, which was measured without it.

| File | Queries | Boost alone: first / top 5 / top 10 | MRR | Re-ranked: first / top 5 / top 10 | MRR |
| --- | ---: | ---: | ---: | ---: | ---: |
| `mathlib-100.yaml` | 66 | 15 / 33 / 42 | 0.358 | 25 / 39 / 42 | 0.471 |
| `mathlib-1000.yaml` | 204 | 72 / 124 / 144 | 0.456 | 99 / 136 / 144 | 0.563 |
| `mathlib-undergrad.yaml` | 392 | 103 / 176 / 205 | 0.343 | 114 / 184 / 205 | 0.367 |
| `mathlib-overview.yaml` | 488 | 203 / 304 / 326 | 0.502 | 214 / 308 / 326 | 0.518 |
| `physlib-api-maps.yaml` | 606 | 302 / 446 / 473 | 0.596 | 354 / 459 / 473 | 0.657 |
| All | 1,756 | 695 / 1,083 / 1,190 | 0.488 | 806 / 1,126 / 1,190 | 0.536 |
| Held out | 866 | 354 / 528 / 578 | 0.492 | 400 / 555 / 578 | 0.534 |

What they show:
- **More answers come first in every file,** most in Mathlib's theorem lists: from 15 to 25 in `mathlib-100` and from 72 to 99 in `mathlib-1000`. Topic names gain least: 11 more in each of `mathlib-undergrad` and `mathlib-overview`.
- **The held-out queries gain too:** from 354 to 400 first, and a mean reciprocal rank from 0.492 to 0.534.
- **Not every query gains.** Of the 1,190 queries with an answer in the top 10, 366 rose, 215 fell and 609 kept their rank.
- **Reordering cannot reach the other 566,** whose answers are not in the top 10 with or without it.

**How it was chosen.**
- **Model.** Three cross-encoders that run on ONNX Runtime were tried on the 42 tuning queries, with an index that also held Mathlib's `@[to_additive]` declarations, like the one the scheduled rebuild now makes, where the boost alone finds 17 / 32 / 35 (MRR 0.578). Each reordered the best 10, 30 or 100 hits, alone or blended with the dense ranks. gte-reranker-modernbert-base did best reordering the best 10 alone: 23 / 32 / 35 (MRR 0.646). The other two had a lower mean reciprocal rank than the boost alone in every setting tried, at best 0.551 (ms-marco-MiniLM-L6-v2) and 0.572 (mxbai-rerank-xsmall-v1).
- **Depth.** On an earlier draft of the query sets (1,709 queries), reordering the best 10 put 776 answers first and 1,098 in the top 5; reordering the best 5 put 767 first and 1,051 in the top 5. Reordering cannot find an answer below the 10th hit.
- **Precision.** The same model quantised to 8-bit integers (151 MB) did worse than the boost alone on that draft: 620 answers first (MRR 0.465), against 669 (MRR 0.485) for the boost alone and 776 (MRR 0.533) at full precision.

### On the current index

Measured on 8 December 2026 on the index the scheduled rebuild now makes: the same commits, read with Mathlib's `@[to_additive]` declarations, 278,391 declarations, bge-small-en-v1.5. Re-ranking the query sets takes hours, so only the 70 known-answer queries were re-ranked.

| Queries | Boost alone: first / top 5 / top 10 | MRR | Re-ranked: first / top 5 / top 10 | MRR |
| --- | ---: | ---: | ---: | ---: |
| Tuning (42) | 17 / 32 / 35 | 0.578 | 23 / 32 / 35 | 0.646 |
| Held out (28) | 12 / 21 / 23 | 0.542 | 12 / 20 / 23 | 0.562 |
| All (70) | 29 / 53 / 58 | 0.563 | 35 / 52 / 58 | 0.613 |
| Query sets (1,756) | 695 / 1,094 / 1,203 | 0.491 | not measured | |
| Their held-out queries (866) | 355 / 536 / 588 | 0.497 | not measured | |

What it shows:
- **Re-ranking gains as on the older index:** 6 more of the 70 answers first, and on the tuning queries the figures of the model's choice above.
- **The additive declarations are found, but not always ranked.** All 9 of the 70 queries answered only by `@[to_additive]` declarations now have their answer in the index. Two find it in the top 10: `sum-nonnegative` (7th, and 4th re-ranked) and `triangle-inequality-norm` (5th, and 6th re-ranked). The other 7, such as `zero-add` and `addition-commutes`, still miss: `zero_add` and `add_comm` are in the index, but not among the first 10 hits.
- **No twin comes first.** No re-ranked first hit among the 70 is the multiplicative twin of an additive answer, such as `mul_comm` for `add_comm`, or the reverse.
- **The query sets, boost alone,** find 13 more answers in the top 10 than on the older index, and the same number first.

## Routing by hierarchy

```bash
uv run physrag quality-oracle --index runs/lookup \
  --queries benchmarks/known-answers.yaml --queries benchmarks/query-sets/physlib-api-maps.yaml
```

An experiment the maintainer asked for on 9 December 2026: would the lookup rank better if it first chose where in Physlib or Mathlib to look, and then searched only there? Before anything is built to make that choice, `physrag quality-oracle` measures how much a perfect choice could gain. It changes nothing in the lookup. It needs the Git objects that `physrag quality-sets` keeps in `--cache-dir`, and fetches them if they are missing.

[The experiment's report](hierarchical-retrieval-report.md) sums up its four steps and what to keep from them.

**The hierarchy.** Each declaration gets a label at every level below. Each label comes from what the index or its sources already hold:

| Level | A declaration's label | For example |
| --- | --- | --- |
| global | The whole index | |
| library | Its library in the lookup order | Mathlib |
| role | Its library and the role of its kind: structure (`structure`, `inductive`), interface (`class`), instance, definition (`def`, `abbrev`, `opaque`, `axiom`) or property (`theorem`, `lemma`) | Mathlib property |
| subject | The first folder below its root | `Mathlib/Algebra` |
| framework | The first two folders below its root, or its file if it is less deep | `Mathlib/Algebra/Group` |
| namespace | Its name without the last part, the same in every library | `Matrix`, for `Matrix.det_mul` |
| API map | The nearest folder above its file that holds an `API-map.md` | A Physlib folder |
| module | Its file | `Mathlib/Algebra/Group/Basic` |

The levels overlap rather than nest: a namespace crosses folders and libraries, and an API map covers a folder of any depth. Only Physlib has API maps, so a Mathlib declaration has no label at that level.

**The oracle.** For each tuning query and each level, the oracle searches only the rows that share a label with one of the query's accepted answers. It ranks them as the lookup ranks a library's rows: the 200 most similar, reordered by the namespace boost. If no answer has a label at a level, it searches the answer's library, and the query counts as a fallback. The oracle reads the answers, so its figures are a ceiling for a router that always picks the right branch, not a score of the lookup. Held-out queries are never measured.

**Checked against `physrag quality`.** At the library level the oracle searches as the lookup does. On the index below, it gave each of the 932 tuning queries the rank `physrag quality` recorded for it.

**Measured** on 9 December 2026 on the index of [On the current index](#on-the-current-index): Physlib at `22985cd1281c`, Mathlib at `e97ceade1435`, 278,391 declarations, bge-small-en-v1.5. The queries are the tuning queries of the known-answer set and of the five query sets: 932. The run took 68 seconds on the laptop of [Measurements](#measurements). Rows is the median number of rows a query's branch holds.

| Level | Rows | First | In the top 5 | In the top 10 | In the top 20 | In the top 50 | In the top 100 | In the top 200 | Mean reciprocal rank |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| global | 278,391 | 332 | 554 | 619 | 678 | 736 | 760 | 783 | 0.459 |
| library (the lookup) | 250,544 | 357 | 590 | 650 | 703 | 761 | 784 | 808 | 0.489 |
| role | 15,998 | 426 | 647 | 709 | 757 | 799 | 827 | 852 | 0.561 |
| subject | 7,108 | 411 | 656 | 722 | 771 | 816 | 837 | 857 | 0.553 |
| framework | 393 | 483 | 719 | 780 | 826 | 876 | 891 | 902 | 0.625 |
| namespace | 330 | 493 | 739 | 792 | 834 | 870 | 884 | 903 | 0.642 |
| API map | 250,544 | 388 | 613 | 676 | 734 | 786 | 802 | 820 | 0.519 |
| module | 34 | 579 | 817 | 865 | 910 | 930 | 931 | 932 | 0.731 |

At the API-map level, 646 queries fell back to their library: all 584 Mathlib queries, all 34 Physlib Alpha queries, and 28 of the 314 Physlib queries. On the 327 tuning queries of `physlib-api-maps.yaml`, 50 of them fallbacks, the API map put 282 answers in the top 10, against 256 for the lookup (mean reciprocal rank 0.681 against 0.599).

What it shows:
- **One top 10 for all libraries loses little.** Ranking every library's rows together, as a comparison with other search engines would, puts 619 answers in the top 10 against 650 in their own library's group.
- **Knowing the subject gains little.** 72 more answers are in the top 10, and the mean reciprocal rank rises from 0.489 to 0.553. Mathlib's subjects are large: the median query's subject holds 7,108 rows.
- **Knowing the framework or the namespace gains most.** 130 and 142 more answers are in the top 10: 83.7% and 85.0% of the queries, against 69.7%. The mean reciprocal rank rises to 0.625 and 0.642. Their branches hold a few hundred rows.
- **The role alone gains about as much as the subject:** 59 more answers in the top 10, and a mean reciprocal rank of 0.561. Whether a query asks for a definition, a structure or a theorem may be easier to tell than where its answer sits.
- **Routing cannot rank within a branch.** Searching only the answer's own file, a median of 34 rows, still leaves 67 answers out of the top 10, and puts 579 of the 932 first.
- **A branch can push an answer down.** The namespace boost counts only the branch's candidates, so a smaller branch can boost a different hit. At the namespace level 25 answers fell, 3 of them out of the top 10; at the framework level, 5 fell and none left the top 10.
- **Most misses are within reach of a router.** Of the 282 queries whose answer the lookup does not put in the top 10, 124 have none in their library's 200 nearest rows. Knowing the framework brings 94 of those within 200.

**What it means.** The experiment aims at a mean reciprocal rank of 0.65 and 85% in the top 10. Perfect routing to a framework or a namespace comes close to that on the tuning queries, but no closer: a router that is sometimes wrong, or that keeps a pool of hits from everywhere so that it can be, will gain less. A router is worth building at the framework or namespace level; one that picks only the subject is not. The ranking within a branch needs work of its own. [Routers tried](#routers-tried) says what came of building one.

**Not used yet.** Physlib City's roles of declarations wait on the maintainer's decision whether to trust and download its build outputs. Mathlib's `overview.yaml` and `undergrad.yaml` name subjects too, but their leaves are the answers of two query sets, so labels taken from them would give those answers away.

### Routers tried

On 9 December 2026, three routers were tried on the same index and the same 932 tuning queries. Each uses only the query's vector and the index. None is used: each made the lookup worse. The held-out queries were not measured, since nothing passed the tuning queries.

**The routers.** Each ranks the frameworks, subjects or namespaces of the answer's library for a query:
- **Prototype:** the mean vector of each branch's declarations, ranked by its similarity to the query.
- **Neighbour votes:** how many of the library's 200 rows most similar to the query each branch holds.
- **Linear:** for each library, a softmax regression from a declaration's vector to its framework. It is trained on the index's own rows, never on a query, with an L2 penalty of 0.0001 or 0.001 and 12 passes of Adam. Training took about 4.5 minutes for each penalty on the laptop of [Measurements](#measurements).

How often each put the answer's framework first, in its first 3 and in its first 10, out of Mathlib's 1,363 frameworks or the other libraries' fewer:

| Router | First | In the first 3 | In the first 10 |
| --- | ---: | ---: | ---: |
| Prototype | 39.3% | 56.0% | 69.3% |
| Neighbour votes | 42.8% | 64.2% | 84.9% |
| Linear, penalty 0.0001 | 44.0% | 60.2% | 74.6% |
| Linear, penalty 0.001 | 42.1% | 57.7% | 72.7% |

**Using them.** Each was tried in a way that never leaves out a row the lookup would rank:
- **As a prior added to the similarity.** Either w times the query's similarity to the row's branch prototype, with w from 0.05 to 0.5. Or β times ln(1 + the other rows of its branch among the 200 or 1,000 most similar), with β from 0.005 to 0.04.
- **By fusing ranks.** Each row scores 1/(60 + its rank in its library) plus 1/(60 + its rank within the routed branches), or half that. The routed branches were the router's first 1 or 3, or, with a perfect router, the answers' own. The routed branches' best 200 join the library's best 200, each ranked as the lookup ranks. With the linear router, a query was routed only when the router's probability for its first framework passed a threshold, from 0 to 0.9.

The best of each, and fusion with a perfect router:

| Configuration | First | In the top 5 | In the top 10 | In the top 200 | Mean reciprocal rank |
| --- | ---: | ---: | ---: | ---: | ---: |
| The lookup | 357 | 590 | 650 | 808 | 0.489 |
| Prototype prior, framework, w 0.05 | 356 | 586 | 650 | 807 | 0.488 |
| Neighbour votes as a prior, subject, 200 rows, β 0.005 | 357 | 581 | 642 | 808 | 0.486 |
| Fusion, neighbour votes' first 3 subjects, second term halved | 322 | 518 | 574 | 806 | 0.436 |
| Fusion, linear router (penalty 0.001) when at least 90% sure: 171 queries routed, 144 rightly | 354 | 576 | 636 | 809 | 0.481 |
| Fusion, perfect router, framework | 480 | 709 | 769 | 894 | 0.619 |
| Fusion, perfect router, namespace | 506 | 744 | 791 | 888 | 0.651 |

What it shows:
- **The fusion works; the routers do not.** With a perfect router, fusing keeps nearly all of the oracle's gain: a mean reciprocal rank of 0.619 and 0.651, against 0.625 and 0.642 for searching the branch alone. Every router tried loses with it.
- **A router that reads the query's vector is right where it is least needed.** Neighbour votes put the answer's framework first for 399 queries. The lookup already did well on those (mean reciprocal rank 0.600), and a perfect router would add only 0.04 there. On the other 533 the lookup is weaker (0.407) and a perfect router would add 0.20, but there the router picks the wrong framework. Confidence does not help: the linear router, when at least 90% sure, was right 144 times out of 171 and still lost.
- **So routing by the query's vector is dropped.** The gain the oracle found is real. Reaching it needs something the 384 numbers of the query's vector do not hold, such as the context an agent works in, or how Physlib uses Mathlib and how declarations depend on each other (Steps 3 and 4 of the experiment).

Not tried: a low-rank similarity for each branch, which the experiment's brief tries only if routing works.

## Mathlib that Physlib uses

An experiment, off unless asked for: the lookup can lift, a little, the Mathlib declarations that Physlib's own declarations refer to. Only `physrag quality --overlay` uses it. `physrag lookup`, the MCP server and the HTTP server do not.

```bash
uv run physrag overlay --native runs/native-full-evidence --out runs/overlay.json
uv run physrag quality --index runs/lookup --overlay runs/overlay.json
```

**The data.** [Physlib City](https://github.com/Sudo-RR/Physlib-knowledge-graph)'s workflow `elaborated-pilot.yml` uploads an artifact, `native-full-evidence`, kept for 14 days. For each declaration under the roots Physlib, PhyslibAlpha and QuantumInfo, it lists the declarations its type and its value refer to directly. `--native` takes a downloaded, extracted copy. `physrag overlay` checks it against its `native.sha256` and keeps, for each Mathlib declaration referred to:
- its module;
- for each root, how many declarations refer to it: by type, by value, and by either.

Imports are not counted: they say what a module can use, not what it uses. An overlay is pinned: `physrag quality` refuses it unless the index holds Physlib at the overlay's revision. [Threat model](threat-model.md) T26 says how the artifact is treated as untrusted.

**The prior.** A Mathlib row whose declaration n declarations of the three roots refer to gains 0.01 × min(1, ln(1 + n) / ln(33)), at most 0.01. The gain is added only when the lookup orders Mathlib's best 200 candidates, beside the namespace boost. So it never adds or removes a candidate, and an exact name is answered before any ranking.

**The overlay measured.** On 9 December 2026, with the maintainer's approval, City's artifact was downloaded from its scheduled run of 6 December 2026 (run 47640708366, City commit `dc3edc8997f5`). It was built from Physlib `22985cd1281c`, the evaluation index's revision, against Mathlib `fc4f59e577fe`, the Mathlib Physlib pins. The index holds Mathlib `e97ceade1435`, so names that changed in between do not join.

- **Declarations read:** 35,807 (Physlib 15,709, PhyslibAlpha 17,085, QuantumInfo 3,013).
- **Mathlib declarations they refer to:** 16,727.
- **By root:** Physlib refers to 9,660 (2,156 by type, 9,586 by value); PhyslibAlpha to 11,214; QuantumInfo to 5,868. 7,067 are referred to by PhyslibAlpha or QuantumInfo but not by Physlib.
- **How often:** the median declaration has 3 referrers; 5,178 have one; 2,729 have at least 32, where the prior stops growing.
- **Joined to the index:** 12,413 of the 16,727 names are Mathlib rows of the index (74.2%). Of the rest:
  - 1,153 are instances;
  - 978 are generated (names such as `proof_1`, `match_1`, `eq_1` or a leading `_`);
  - 2,183 are other names: private ones, ones renamed between the two Mathlib revisions, and ones the index leaves out.
- **Size and speed:** `physrag overlay` took 7 seconds on the laptop of [Measurements](#measurements), and the overlay file is 2.0 MB.

**Choosing the prior.** Only the tuning queries of [the lookup's evaluation](../benchmarks/README.md#the-lookups-evaluation) were used. 584 of them have their answer in Mathlib:
- 222 have an answer that Physlib, PhyslibAlpha or QuantumInfo refers to ("used"): 102 from `mathlib-undergrad`, 91 from `mathlib-overview`, 14 from the known answers, 10 from `mathlib-1000` and 5 from `mathlib-100`.
- 362 have none ("not used").

None of these queries is asked in a physics context. They are mathematics, so "not used" stands in for the brief's new-physics queries that need Mathlib which Physlib has not used yet.

Each try, on the 584 queries:
- **Bounded priors,** added to the similarity before the best 200 are chosen. The prior was w × 1 for a declaration used at all, or w × min(1, ln(1 + n) / ln(33)), with n counting all three roots or Physlib alone. w was 0.005, 0.01 or 0.02.
- **Candidate fusion:** each row scores 1/(60 + its rank in Mathlib) plus v/(60 + its rank among the used rows), with v 0.5 or 1.

Wins and losses count queries whose reciprocal rank in the top 10 rose or fell.

| Configuration | First | Top 5 | Top 10 | Top 200 | Mean reciprocal rank | Used | Not used | Wins / losses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| The lookup | 180 | 330 | 373 | 474 | 0.416 | 0.421 | 0.413 | |
| Used at all, w 0.005 | 188 | 332 | 378 | 478 | 0.429 | 0.461 | 0.409 | 40 / 8 |
| Used at all, w 0.01 | 189 | 335 | 380 | 481 | 0.431 | 0.472 | 0.405 | 44 / 19 |
| Used at all, w 0.02 | 190 | 337 | 385 | 484 | 0.435 | 0.514 | 0.386 | 65 / 44 |
| ln(1 + n), w 0.005 | 189 | 332 | 376 | 478 | 0.428 | 0.454 | 0.412 | 32 / 4 |
| ln(1 + n), w 0.01 | 190 | 332 | 379 | 480 | 0.432 | 0.467 | 0.410 | 44 / 10 |
| ln(1 + n), w 0.02 | 198 | 339 | 386 | 484 | 0.443 | 0.512 | 0.401 | 61 / 20 |
| ln(1 + n), Physlib alone, w 0.005 | 186 | 331 | 376 | 477 | 0.425 | 0.444 | 0.413 | 23 / 3 |
| ln(1 + n), Physlib alone, w 0.01 | 189 | 333 | 378 | 477 | 0.429 | 0.459 | 0.411 | 36 / 8 |
| ln(1 + n), Physlib alone, w 0.02 | 197 | 335 | 386 | 478 | 0.441 | 0.498 | 0.405 | 54 / 16 |
| Fusion, v 0.5 | 136 | 292 | 373 | 488 | 0.347 | 0.557 | 0.218 | 73 / 177 |
| Fusion, v 1 | 111 | 201 | 287 | 491 | 0.265 | 0.571 | 0.077 | 81 / 237 |
| **Kept:** ln(1 + n), w 0.01, among the best 200 | 190 | 332 | 378 | 474 | 0.431 | 0.466 | 0.410 | 43 / 9 |

What it shows:
- **Fusion is a filter in all but name.** It lifts the used answers, but the queries whose answer Physlib never used fall from 0.413 to 0.218 or 0.077.
- **A bounded prior helps the used answers and costs the others a little.** The cost grows with w.
- **The weight was chosen by a rule fixed before the held-out queries were measured:** the highest mean reciprocal rank on the 584 queries, among priors that cost the "not used" queries at most 0.005. That is ln(1 + n) with w 0.01.
- **Where the prior is added barely matters.** Added among the best 200 rather than before they are chosen, it ranks 565 of the 584 queries the same, without touching the index's search. It loses the 6 answers the prior brought into the best 200, and 0.001 of mean reciprocal rank. That variant is the one kept.

**Measured once on the held-out queries.** The weight was pushed in commit `b5ab3a8` first, so the held-out figures could not change the choice. `physrag quality` then ran on the six query files, with and without `--overlay`. Its baseline matches the lookup's recorded figures. "Used" means an answer named in the overlay. The Physlib and Physlib Alpha queries rank exactly as before: 348 tuning and 290 held out.

| Queries | Count | Hit@1 | Hit@5 | Hit@10 | MRR@10 | Wins / losses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Tuning, all | 932 | 38.3% → 39.4% | 63.3% → 63.5% | 69.7% → 70.3% | 0.489 → 0.499 | 43 / 9 |
| Tuning, Mathlib | 584 | 30.8% → 32.5% | 56.5% → 56.8% | 63.9% → 64.7% | 0.416 → 0.431 | 43 / 9 |
| Held out, all | 894 | 41.1% → 41.8% | 62.3% → 63.5% | 68.3% → 69.2% | 0.498 → 0.505 | 41 / 7 |
| Held out, Mathlib | 604 | 36.1% → 37.3% | 55.8% → 57.6% | 62.6% → 63.9% | 0.443 → 0.454 | 41 / 7 |
| Held out, Mathlib, used | 208 | 33.7% → 37.0% | 51.0% → 56.7% | 58.2% → 62.5% | 0.410 → 0.445 | 41 / 3 |
| Held out, Mathlib, not used | 396 | 37.4% → 37.4% | 58.3% → 58.1% | 64.9% → 64.6% | 0.460 → 0.458 | 0 / 4 |

On the held-out queries the gain is smaller than on the tuning queries, and of the same kind. Mean reciprocal rank rises by 0.007 overall and by 0.011 on Mathlib. The queries whose answer Physlib never used lose 0.002: four fall and none rises. The experiment's targets, a mean reciprocal rank of 0.65 and 85% in the top 10, remain far off.

**Cost.** The cost was measured through the lookup service: 300 tuning queries after 10 to warm up, twice without the overlay and twice with it.
- **Speed:** a query took 31 ms at the median either way. The 95th percentile varied from run to run, between 38 and 57 ms, with or without the overlay.
- **Memory:** the overlay adds 11 MB to the process's peak, 924 MB against 913 MB.
- **Opening:** opening the index and computing the prior took under a second.

**Rolling back.** Leave out `--overlay`. Nothing else reads an overlay, and without one the lookup ranks exactly as before.

Not tried:
- **Searching the Mathlib that the query's physics framework uses,** the brief's first step for mathematics asked in a physics context. No query set says which framework a query comes from.
- **The prior with `--rerank`.** The reranker reorders the first 10 hits after the prior has ordered them.

## Expanding along dependencies

Step 4 of the experiment's brief asked whether a declaration dependency graph helps the lookup find answers its 200 candidates miss. The answer, on 9 December 2026: not by enough to keep, given the only graph that fits the index. Nothing here is built into PhysRAG.

**The sources.** Each was checked for its revision, the meaning of its edges, its coverage and its licence:

| Source | What it holds | Revision | Edges | Licence | Used |
| --- | --- | --- | --- | --- | --- |
| Physlib City's native metadata, as in [Mathlib that Physlib uses](#mathlib-that-physlib-uses) | The direct references of every Physlib, PhyslibAlpha and QuantumInfo declaration | Physlib `22985cd1281c`, the index's; Mathlib `fc4f59e577fe`, Physlib's pin | By type and by value, kept apart. None inside Mathlib | Apache-2.0 | Yes |
| [MathlibGraph](https://huggingface.co/datasets/CloK-Lab/MathlibGraph) | 308,129 Mathlib declarations, 8,436,366 edges | Mathlib `534cf0b`, 2 February 2026: ten months older than the index's | Source to target only. 74.2% are synthesized rather than read from Lean, and its summary says that splitting statement from proof edges "requires Lean extraction not in current dataset" | Apache-2.0 | No: too old, and its edges cannot be kept apart by kind. Its 584 MB edge file was not downloaded |
| [result-graph](https://github.com/PierreSenellart/result-graph) | The extractor City runs, for a project already built | Any | Statement and proof, kept apart | Apache-2.0 | No: a tool, not data. A graph of Mathlib means importing all of Mathlib in Lean, which the brief says not to start unasked |
| [LeanAtlas](https://github.com/VANvonZHANG/LeanAtlas) | A Neo4j graph of Mathlib and a web explorer | Built locally from a Mathlib checkout, in about an hour | Kernel dependencies, and extends, instance, field and constructor relations | MIT | No: it needs that build and a graph server, and no copy is hosted |
| [mathlib-graph](https://github.com/MatthewBhattacharya/mathlib-graph) | A DuckDB atlas of Mathlib | Not checked | 387K edges | None | No: no licence |

**The graph.** City's references were joined to the index by exact name:
- **Declarations:** 27,146 of the 35,807 referring declarations are rows of the index. The other 8,661 have generated or private names.
- **Edges:** 379,734 by type and 807,063 by value reach a row the index serves:
  - Physlib to Physlib: 46,672 and 72,360;
  - Physlib to Mathlib: 89,954 and 228,383;
  - PhyslibAlpha to Physlib: 14,763 and 19,626;
  - PhyslibAlpha to PhyslibAlpha: 49,189 and 80,641;
  - PhyslibAlpha to Mathlib: 179,156 and 406,049.

  Kept as adjacency lists in memory; no graph server.
- **Headroom:** of the 932 tuning queries, the lookup's 200 candidates miss the answer of 124: 110 in Mathlib and 14 in Physlib or Physlib Alpha.
  - **Mathlib misses:** one hop along references from the lookup's first 10, 50 or 200 Physlib and Physlib Alpha hits reaches 17, 29 or 37 of the 110.
  - **Physlib and Physlib Alpha misses:** one hop either way from the first 10, 50 or 200 hits in the answer's own library reaches 5, 7 or 11 of the 14.
  - **No Mathlib edges:** the graph has no edges inside Mathlib, so nothing reaches a Mathlib answer from Mathlib hits.

**Expansion tried,** on the tuning queries only. The seeds were the lookup's first k hits, k 10 or 50. Their neighbours joined the 200 candidates, and each neighbour gained β / ln(e + d), where d counts the declarations that refer to it, so constants used everywhere gain little. β was 0.01, 0.02 or 0.05, and there were two kinds:
- **Same library:** neighbours either way, for every query.
- **Cross-library:** for a Mathlib query, the Mathlib declarations that the first k hits in Physlib and in Physlib Alpha refer to.

| Expansion | Mathlib queries: top 10 / top 200 / MRR | Physlib and Alpha queries: MRR | Wins / losses |
| --- | --- | ---: | ---: |
| None: the lookup | 373 / 474 / 0.416 | 0.613 | |
| Cross-library, k 10, β 0.01 | 378 / 475 / 0.419 | 0.613 | 19 / 8 |
| Cross-library, k 10, β 0.02 | 381 / 476 / 0.423 | 0.613 | 28 / 14 |
| Cross-library, k 10, β 0.05 | 383 / 475 / 0.426 | 0.613 | 32 / 30 |
| Cross-library, k 50, β 0.01 | 379 / 479 / 0.421 | 0.613 | 23 / 9 |
| Cross-library, k 50, β 0.02 | 381 / 480 / 0.425 | 0.613 | 32 / 18 |
| Cross-library, k 50, β 0.05 | 383 / 481 / 0.420 | 0.613 | 35 / 41 |
| Same library, k 10, β 0.01 | 373 / 474 / 0.416 | 0.605 | 20 / 33 |
| Same library, k 10, β 0.02 | 373 / 474 / 0.416 | 0.605 | 31 / 44 |
| Same library, k 10, β 0.05 | 373 / 474 / 0.416 | 0.562 | 35 / 84 |
| Same library, k 50, β 0.01 | 373 / 474 / 0.416 | 0.604 | 16 / 33 |
| Same library, k 50, β 0.02 | 373 / 474 / 0.416 | 0.599 | 24 / 48 |
| Same library, k 50, β 0.05 | 373 / 474 / 0.416 | 0.554 | 33 / 86 |

Both kinds together added up as the two separately. Then cross-library expansion was tried on top of [the overlay's prior](#mathlib-that-physlib-uses), the option that Step 3 kept. Wins and losses are counted here against the overlay alone:

| On the Mathlib tuning queries | Top 10 | Top 200 | MRR | Wins / losses |
| --- | ---: | ---: | ---: | ---: |
| The overlay alone | 378 | 474 | 0.431 | |
| With cross-library, k 10, β 0.01 | 379 | 476 | 0.431 | 12 / 14 |
| With cross-library, k 10, β 0.02 | 382 | 475 | 0.434 | 24 / 19 |
| With cross-library, k 50, β 0.01 | 381 | 482 | 0.433 | 15 / 17 |
| With cross-library, k 50, β 0.02 | 385 | 481 | 0.436 | 29 / 22 |

What it shows:
- **Expanding within Physlib hurts.** Every setting lowered the Physlib and Alpha queries' mean reciprocal rank, from 0.613 to between 0.554 and 0.605. Their misses are few, and the neighbours of good hits crowd out good hits.
- **Expanding from Physlib into Mathlib helps a little on its own.** It adds up to 0.009 of mean reciprocal rank, at about two wins per loss. It brings at most 7 of the 110 missed Mathlib answers among the candidates, although one hop reaches up to 37 of them.
- **Beside the overlay, it adds nothing clear.** The two carry the same signal, which Mathlib Physlib uses, and the overlay carries it more cheaply. So no expansion is kept, and the held-out queries were not measured.
- **Personalised PageRank was not tried.** The brief tries it only if simple expansion leaves measurable headroom. Here Mathlib nodes have no outgoing edges, so PageRank could add only Physlib-to-Physlib-to-Mathlib paths to what one hop already gives, and one hop's gain beside the overlay is within noise.
- **Type and value edges were not tried apart.** The graph keeps them apart, but each expansion followed both.

**What would change this: edges inside Mathlib, at Physlib's Mathlib revision.** Most misses are in Mathlib (110 of 124), and this graph cannot walk from a Mathlib hit. The source that would fit is City's own export, `scripts/native-lean-metadata.lean`, run with Mathlib as a root in City's workflow:
- it is at the same revision and from the same extractor;
- it keeps type and value apart;
- it needs no new tool.

It is the maintainer's decision, as a change to City. Its output would need checking for size first: City's Physlib export averages 8 KB a declaration, and the index holds 250,544 Mathlib declarations.

**Linking City's Mathlib stations to an explorer.** The brief asked for verified deep links from City's Mathlib stations to an existing Mathlib explorer.
- **Mathlib's own documentation works now.** It has one anchor per declaration, at `https://leanprover-community.github.io/mathlib4_docs/<module, dots as slashes>.html#<full name>`. Eight declarations drawn at random from the overlay all had their anchor on 9 December 2026.
- **Those links need checking when they are made.** The documentation follows Mathlib's `master` branch, not Physlib's pinned revision. So a link should be made only after its anchor is found on the page, with a source link at the pinned commit as the fallback. City's knowledge-base plan asks for that: "External search links only with verified identifier/revision contracts."
- **Reverse links are not supported.** Mathlib's documentation offers no way to link back. result-graph can add figures to documentation that its user builds, not to Mathlib's published pages.
- **LeanAtlas's deep links are not usable yet.** They are module-level views encoded in the page address, and need a hosted copy that does not exist. Its declaration pages need its server.

This work belongs in City, not PhysRAG. No retrieval waits on it.

**Followed up on 10 December 2026.** City then published frozen graphs of Mathlib and Physlib with edges inside Mathlib, at the index's revisions. [The graph retrieval report](graph-retrieval-report.md) tries them: following the declarations named in the first Mathlib hits' statements raises held-out MRR@10 from 0.498 to 0.514, opt-in through `physrag quality --graph` ([docs/graph.md](graph.md)).

## Measurements

Taken on 5 December 2026 on the laptop of [docs/dense-prototype.md](dense-prototype.md), with bge-small-en-v1.5: two runs of 20 queries of each kind, in one process per run. Ranges give both runs. The full-size index is the prototype's synthetic one: the real records of Physlib and Mathlib, with random vectors, so its timings are real but its hits are not.

| | Physlib index | Full size (synthetic) |
| --- | ---: | ---: |
| Rows | 29,159 | 292,273 |
| Open the index | 0.25–0.39 s | 0.38–0.72 s |
| Place every row in its library | 0.02 s | 0.36–0.46 s |
| Load the model (words only) | 0.82–1.09 s | 0.76–0.89 s |
| Exact name, median | 0.06–0.07 ms | 0.08 ms |
| Words, median | 14.4–17.5 ms | 35.8–39.3 ms |
| Words, slowest | 64–133 ms | 124–207 ms |

The second run listed every query: in both indexes the first search in words was the slowest, probably because the vectors were not yet in memory, and the rest took 11 to 18 ms on Physlib and 28 to 40 ms at full size. At full size a search in words takes a little longer than `physrag dense search` (about 31 ms), perhaps because each library's rows are scanned separately; that cause is not measured. A whole command adds the start of Python and `uv run`: on the Physlib index, an exact name took 0.95 s and a search in words 1.84 s. The MCP server's times per query have not been measured.

On 8 December 2026, on the same laptop, choosing each library's hits from its 200 nearest rows (the namespace boost) raised the median search in words, in one process with the query already embedded, from 17.5 ms to between 22 and 25 ms at full size (70 queries, two runs).
