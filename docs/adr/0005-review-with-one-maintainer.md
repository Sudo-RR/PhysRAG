# ADR 0005: Review with one maintainer

- **Status:** Proposed
- **Date:** 2026-12-05
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review
- **Specification:** §9.2, §10.1, §10.3, §10.4, §12

## Context

PhysRAG has one human maintainer. On 5 December 2026 the maintainer stated that no second reviewer is available, and that the project proceeds without one. This record proposes what independent review means under that constraint, and what replaces it where it cannot happen.

### What the rules ask

- **[SPECIFICATION §9.2](../../SPECIFICATION.md#92-for-agents-by-agents--development-contract):** agents propose changes; humans own the release policy, trust registry, benchmark gates, architecture decisions, credentials and security exceptions. It requires "independent review for changes to extraction, trust, publication, schema or benchmarks".
- **[AGENTS.md](../../AGENTS.md#changes-that-need-independent-human-review):** the same five areas need independent human review, ticked in the pull request template. Agents never approve or merge their own pull requests.
- **[§10.1](../../SPECIFICATION.md#101-dataset-construction):** relevance judgements are "manually adjudicated", and test queries are judged by pooling every system's top 20 results.
- **[§10.4](../../SPECIFICATION.md#104-end-to-end-agent-experiments):** an agent's work unit counts as accepted only if it "independently passes semantic/API review", with reviewers blinded to the retrieval condition.
- **[§12](../../SPECIFICATION.md#12-delivery-sequence-and-definition-of-done):** v1.0 needs an "independent release approval".

### How changes reach `main`

[Threat T20](../threat-model.md#t20-unreviewed-changes-to-trust-settings-or-gates) records the repository ruleset, read back on 4 December 2026:
- every change goes through a pull request with one approving review, and no one may bypass the ruleset;
- agents open pull requests as the GitHub App `physrag[bot]`;
- GitHub does not let an author approve their own pull request.

So with one human, every pull request is opened by `physrag[bot]` and approved by the maintainer. A pull request the maintainer opened could not be approved by anyone.

### Where one human is enough

Most changes are written by agents. The maintainer did not write them, so the maintainer's review is a human review independent of the author. This covers §9.2 for agent-written code, schemas, rules and documents.

Pull requests 6, 7 and 9 went this way: opened by `physrag[bot]` and approved by the maintainer. Pull requests 1 to 5 were opened from the maintainer's own account, before `physrag[bot]` existed, and GitHub records no approving review on them.

It also covers two later steps, as long as agents do the work being reviewed:
- **§10.4:** the maintainer reviews agents' work units, blinded by tooling to the retrieval condition.
- **§12:** agents build the release, and the maintainer approves it.

### Where it is not

Some benchmark data can only be written by a person, and here that person is the maintainer:
- **External reuse labels** ([benchmarks/README.md](../../benchmarks/README.md#external-reuse-tasks)): whether Tau Ceti held material relevant to a Physlib change. The maintainer decided on 5 December 2026 to write them.
- **Relevance judgements** for evaluation queries (§10.1), when query sets are built.
- **Exclusions after the draw** ([benchmarks/README.md](../../benchmarks/README.md#exclusions-after-the-draw)).

For these, nobody independent of the author can review. Committing them through `physrag[bot]` would make the maintainer's approval look like an independent review when it is not.

### Size of the labelling work

Estimates, from the generator's run on 5 December 2026 ([benchmarks/README.md](../../benchmarks/README.md#labelling)):
- The external category needs 10 relevant development tasks and 50 relevant test tasks. Tau Ceti's own 4 test tasks count toward the 50.
- 128 development and 194 test tasks were set aside for labelling.
- So the maintainer labels at least 56 tasks, if every one is relevant, and at most 322. How many it takes depends on how many turn out relevant, which is unknown until labelling starts.

## Decision

Proposed:

### 1. The maintainer's review of agent work is the independent review

When an agent wrote a change and the maintainer reviews it, §9.2's independent review is met. Pull request descriptions say who reviewed it.

### 2. Data the maintainer writes is disclosed as not independently reviewed

This applies to labels, relevance judgements and exclusions written by the maintainer.
- The pull request that adds them says the content is the maintainer's, that `physrag[bot]` only committed it, and that no one independent reviewed it.
- Every report or document that uses them says they were written by one person and not independently reviewed, and gives the re-check results in decision 4.
- No document calls them independently reviewed.

### 3. Written before results, as before

Labels and judgements for a split are final before any result on that split is inspected (§10.1). Exclusions are recorded before results, with a reason. This rule is unchanged; with no reviewer, it is the main protection against fitting labels to results.

### 4. A blind re-check replaces a second labeller

For labels and relevance judgements:
- **Batches.** A batch is the labels added in one pull request.
- **Sample.** For each batch, 20% of its labels, rounded up, are chosen by SHA-256 of a fixed seed and the task ID, in the same way as the external reuse set-aside. The choice does not depend on the label.
- **Re-labelling.** At least 7 days after the batch's last label, the maintainer labels the sample again without seeing the first labels. The tooling shows only the task.
- **Record.** Both labels are kept. Where they disagree, the maintainer records which stands and why.
- **Report.** `physrag benchmark tasks` reports, for each split, how often the two labels agree on relevance, with a Wilson 95% interval, pooled over all batches.
- **Threshold.** If a batch's sample agrees less than 80% of the time, the maintainer re-reads every label in that batch against the written criteria and records any change before the batch counts. If the criteria were unclear, the maintainer clarifies them in benchmarks/README.md and says from which batch the new wording applies.
- **Timing.** The re-check of every batch used for a split ends before any result on that split is inspected.

The maintainer sets the 20%, the 7 days and the 80% on acceptance; the values here are proposals.

The re-check measures consistency, not correctness. A criterion the maintainer applies consistently but wrongly passes it. Decision 2 discloses this.

### 5. Mechanical checks run in CI

A labels change fails CI unless:
- it matches the labels schema;
- each label names a task that was set aside and has a reference commit;
- a relevant label names at least one module, and a label that is not relevant names none;
- every module it names exists in the reference repository at the task's reference commit, read from Git objects without building or running anything;
- every re-check names a task in its batch's sample.

### 6. Agents are not reviewers

Agents never approve or merge, never act as the second labeller or reviewer, and never write labels or judgements. An agent may copy the maintainer's labels into the file, check them as decision 5 describes, and build the tooling.

### 7. Releases

The maintainer's approval is the release approval in §12. Release notes say that one person approved the release, and point to decision 2's disclosures.

## Options considered

- **A second human reviewer.** None is available, as of 5 December 2026. If one becomes available, see Consequences.
- **An agent as reviewer or second labeller.** Rejected:
  - §9.2 gives benchmark gates to humans, and AGENTS.md forbids agents from approving.
  - The agent builds the systems the labels will score. Its judgements could favour them, so it is not independent of what is measured.
  - §10.1 asks for manually adjudicated judgements.
- **Treating the maintainer's approval of a `physrag[bot]` pull request as independent review of the maintainer's own data.** Rejected: GitHub would show an approval, but no one independent would have read the content. That would misstate the review.
- **Dropping the requirement without a record.** Rejected: AGENTS.md forbids weakening a gate, and this record is how the change is made visible.
- **Asking outside people to review labels,** for example in the Physlib or Tau Ceti communities. Not relied on, since no one is committed to it. Any outside review that happens is recorded beside the labels.
- **Paid annotators.** Not pursued: it needs a budget and an agreement, neither of which exists.

## Consequences

- **What results can claim.** Results built on the maintainer's labels or judgements rest on one person's judgement, checked only for consistency. Reports of gates Q05 to Q08 (§10.3) say so.
- **Follow-up changes**, each in its own pull request:
  - the labels schema gains re-check records (a schema change);
  - `physrag benchmark tasks` reports the agreement;
  - a CI check implements decision 5;
  - the labelling tooling hides the first labels during a re-check;
  - AGENTS.md, the pull request template, benchmarks/README.md and threat T20 are updated to match.
- **Workload.** The re-check adds about a fifth to labelling: between 12 and 65 more labels for the external reuse tasks, by the estimate in Context.
- **Query judgements are the larger cost.** §10.1 asks for 1,200 held-out queries, each test query judged over every system's top 20 results. If each pool holds 40 to 80 distinct results, an unmeasured estimate, judging the test queries is tens of thousands of judgements for one person. A separate ADR will propose the query sets' scope when they are designed; it will be measured on the first pool built.
- **If a second human joins,** a new ADR supersedes this one. The re-check records stay as history, and labels written before then stay disclosed as decision 2 says.
