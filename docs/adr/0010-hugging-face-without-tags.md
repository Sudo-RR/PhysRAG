# ADR 0010: The Hugging Face index without tags

- **Status:** Proposed
- **Date:** 2026-12-31
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review, after the first Hugging Face publish failed to tag its commit
- **Specification:** §8.3, §11.2

## Context

This changes [ADR 0009](0009-hugging-face-publishing.md), decisions 3, 6 and 7.

ADR 0009 tags each index's commit `index-NAME`, marks one a day `stable-YYYYMMDD`, squashes the history monthly, and rolls back by tag. All of that needs refs: tags, and a rewrite of `main` for the squash.

The first publish, run 53037248523 on 31 December 2026, committed the index (`f4096fa5`), then tried to tag it. Hugging Face answered 404, "Dataset 'RithwikR/physrag-index' not found", which is how it refuses a token it won't authorise. A re-run gave the same: the upload found nothing new to commit, and the tag was refused again. The token comes from the Trusted Publisher (ADR 0009, decision 2), whose documentation says it "can push to the repo" and says nothing about refs. A squash with it was not tried.

The other way to make tags would be a stored Hugging Face token, which §11.2 forbids for workflows.

## Decision

1. **A commit's title names its index:** `Index NAME`, then anything else. `physrag dense download` resolves the revision to a full commit SHA, then reads that commit's title from the Hub's API (`/commits/<sha>?limit=1`) to name the index, where it read the tag before. A commit whose title names no index is refused.
2. **Versions are pinned by full commit SHA.** `--revision` still accepts a branch or a tag, for any a maintainer makes by hand.
3. **Rollback by commit SHA:** the rebuild's `publish_index` takes an `index-NAME`, for a GitHub release's files, or a full commit SHA of the dataset, for that commit's files, committed again to `main` with the same title.
4. **No stable tags and no automated squash.** The daily check (ADR 0009, decision 8) stays, and its summary names the commit it checked. A maintainer may squash by hand with their own token. The card says a pin may stop working after that.

## Options considered

- **A stored Hugging Face token for the tag and squash jobs.** That makes tags and squashes possible, but breaks §11.2's no-secrets rule. Not chosen; a maintainer can decide otherwise.
- **A small file in each commit naming the index.** It would work, but it would be a file outside the index, and the manifest doesn't list it. The title is already written by the publish jobs. Not chosen.
- **Ask Hugging Face whether Trusted Publisher tokens can be given ref rights.** Worth doing; it doesn't block this.

## Consequences

- Downloads work without tags, and the first publish's commit already has a title that names its index.
- There's no named stable version: a user who wants one pins the commit a passing daily check names.
- **The history grows by one commit per published index.** Hugging Face reported the test dataset's storage as both versions' full sizes added together, so the storage may grow by about 1.2 GB per index until someone squashes. Whether that counts against a quota is not known.
