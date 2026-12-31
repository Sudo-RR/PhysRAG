# ADR 0009: The index and the trees published on Hugging Face

- **Status:** Proposed
- **Date:** 2026-12-31
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review, from the maintainer's request of 31 December 2026 to use Hugging Face for models and data and GitHub Actions for building, following other retrieval projects' practices
- **Specification:** §6.3, §8.3, §9.2, §11.2

## Context

- **Today the index is a GitHub release,** tagged `index-NAME`, made by the rebuild's publish job; 2 are kept ([ADR 0005](0005-tiered-lookup.md), decision 4; [ADR 0006](0006-mathlib-at-physlib-pin.md), decision 2). The trees are the release `trees-20261230`.
- **Frontier changes often,** about every 10 minutes on the morning of 31 December 2026, and the watcher follows each change within minutes ([ADR 0008](0008-frontier-and-its-pins.md)).
- **Each release uploads the whole index,** 1.17 GB, however little changed. Following a busy Frontier, that could be tens of GB a day: an estimate, not a measurement.
- **A release is deleted when 2 newer ones exist,** so a slow download can lose its release partway. The watcher waits until the newest index is 30 minutes old to limit this.
- **Other projects** (read on 31 December 2026):
  - LeanExplore serves timestamped versions from its own storage bucket, with a `latest.txt` pointer, a manifest with each file's SHA-256, 3 versions kept, and a rollback command. It rebuilds daily and publishes every 30 minutes from its own server.
  - Lean Finder keeps its model, corpora and indexes in one Hugging Face model repository, one file per Mathlib release, updated once.
  - General retrieval indexes on Hugging Face (NeuML's txtai Wikipedia, Cohere's Wikipedia embeddings) document their source snapshot and build steps in the card, and update by hand.
- **Hugging Face** (its documentation, read on 31 December 2026):
  - stores large files in chunks of about 64 KB found by content, and uploads only chunks it lacks, so a file with rows inserted should upload only around the changes;
  - keeps every commit downloadable, by branch, tag or full commit SHA;
  - lets GitHub Actions upload without a stored token (Trusted Publishers): the job's GitHub identity token is exchanged for a Hugging Face token that lasts an hour and can write only to one repository, pinned to a GitHub repository, branch and workflow file;
  - describes free public storage as "best-effort", and old versions count; says the experience "starts to degrade after a few thousand commits", and offers squashing the history, which deletes it permanently;
  - publishes no free-plan download (egress) allowance.

- **Measured on 31 December 2026** ([run 53016504738](https://github.com/Sudo-RR/PhysRAG/actions/runs/53016504738), `hf-upload-measure.yml`, to the test dataset `RithwikR/physrag-index-test`, with Trusted Publishers and no stored token):

  | Upload | Index | Index bytes | Bytes sent | Seconds |
  | --- | --- | ---: | ---: | ---: |
  | 1, first | `index-20261231T154216916703Z` | 1,178,557,424 | 2,177,754,320 | 11 |
  | 2, the next rebuild | `index-20261231T175223544448Z` | 1,178,638,887 | 3,817,538 | 4 |

  - The second upload sent **0.32%** of its index's size: only the chunks that changed, plus the client's requests.
  - The first sent 1.85 times its index's size. Bytes sent count every interface but loopback, so they include protocol overhead and anything else the runner sent; why the first upload sent so much more than the data is not known.
  - Afterwards the dataset reported `usedStorage` 2,357,186,880 bytes, the two indexes' full sizes added together. Storage seems to count each version in full, although the chunks are shared. Not confirmed with Hugging Face.

## Decision

The measurement above showed a second index uploads at 0.32% of its size, the condition this decision was drafted to wait for.

1. **Two repositories on Hugging Face:**
   - a **dataset** for the index, with a dataset card: sources and their commits, extraction version, models and their checksums, licences (Mathlib, Physlib and PhyslibFrontier are Apache-2.0), how to reproduce, and how to pin a version;
   - a **model** for the trees, with a model card: training data, evaluation results with their splits, intended use and limitations.
   The embedding and re-ranking models stay at their own repositories, pinned by revision and checksum as now.
2. **Published by the rebuild with Trusted Publishers,** pinned to `Sudo-RR/PhysRAG`, branch `main` and the publish workflow. No Hugging Face token is stored, and no workflow uses secrets (§11.2).
3. **One commit per index:** all files uploaded, then committed together, so no commit holds a mismatched set. The commit is tagged `index-NAME`, as releases are now. `main` always holds the newest index.
4. **Versions a client can choose:** the newest (`main`), a tag, or a full commit SHA. `physrag dense download` resolves what it fetches to a full commit SHA, records it, and checks every file against the manifest's SHA-256, as now. `--revision` pins one.
5. **At most one publish an hour.** The watcher still starts rebuilds within minutes; a rebuild that finds the last publish under an hour old updates its cached store but doesn't publish.
6. **History kept small:** one tag a day is marked stable (`stable-YYYYMMDD`); the history is squashed monthly, and the card says pins older than a month may stop working. The index and trees of a published evaluation are kept in their own repositories, or tagged, and never squashed.
7. **Rollback** re-commits an earlier commit's files to `main`, which Hugging Face copies without uploading them again: a workflow input names the commit.
8. **A daily health check** downloads the newest index, checks it, and fails loudly if it is missing, broken, or older than a day while Frontier has moved.
9. **Changeover:** GitHub releases continue alongside Hugging Face for at least 4 weeks; `physrag dense download` reads Hugging Face first and falls back to the newest release. Releases stop only after that, by the maintainer's decision.

## Options considered

- **Stay on GitHub releases.** Nothing new to trust or learn, but every publish uploads the whole index, a release can vanish mid-download, and only 2 versions exist. Not chosen if the measurement shows deduplication works.
- **Own storage bucket, as LeanExplore does** (for example Cloudflare R2). Full control, but it needs a stored key, which §11.2 forbids for workflows, and possibly a bill. Not chosen.
- **Hugging Face with a stored token.** Simpler to set up, but breaks §11.2's no-secrets rule. Not chosen: Trusted Publishers needs none.
- **Upload on every Frontier change, without the hourly cap.** Freshest, but up to about 100 commits a day, so a squash every few weeks or sooner. Not chosen.

## Consequences

- **A new trust boundary:** Hugging Face holds what users download. The checksums in the manifest, checked on download, still decide whether a file is used, and the commit SHA is recorded. The threat model gains Hugging Face as a publication channel.
- **The publish job installs the `hf` client** from `uv.lock` (huggingface-hub and hf-xet, already locked through tokenizers), so it runs locked Python where today it runs only `gh`.
- **The publish job asks GitHub for an identity token** (`id-token: write`) instead of `contents: write`.
- **Users still download whole files:** Hugging Face's client "no longer uses a local chunk cache for downloads", so each update is about 1.2 GB for them. Only publishing gets cheaper.
- **Storage may count each version in full:** after two indexes the test dataset reported their full sizes added together, about 1.2 GB per published index, so the hourly cap and monthly squash matter for the quota, not only for the commit count.
- **Unknowns remain:** the free download allowance, whether downloads by anonymous users count against it, and whether squashing keeps older tags. These are to be asked of Hugging Face or checked before the changeover ends.
- **The maintainer** creates the two repositories and adds the Trusted Publishers, and owns their settings (§9.2).
