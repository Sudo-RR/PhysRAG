# Architecture decision records

An architecture decision record (ADR) states one decision: the problem, the options, the choice and what follows from it. [SPECIFICATION §14](../../SPECIFICATION.md#14-decisions-requiring-ratification-and-current-status) lists the decisions that need one.

## Who decides

Humans own architecture decisions ([SPECIFICATION §9.2](../../SPECIFICATION.md#92-for-agents-by-agents--development-contract)).

- An agent may draft an ADR, always with status **Proposed**.
- Only a maintainer moves an ADR to **Accepted** or **Rejected**, in a pull request a human approves.
- An accepted ADR is never rewritten. To change the decision, write a new ADR and mark the old one **Superseded by ADR NNNN**.

Until an ADR is accepted, code may follow it, but nothing irreversible may depend on it: no published snapshot, no deployment, no deleted data.

## Index

| ADR | Title | Status |
| --- | --- | --- |
| [0001](0001-primary-stack.md) | Primary stack | Proposed |
| [0002](0002-upstream-build-caches.md) | Prebuilt upstream build caches | Proposed |
| [0003](0003-serving-engines.md) | Serving engines for the snapshot bundle | Accepted |
| [0004](0004-retrieval-models.md) | Retrieval models and the declaration graph | Proposed |
| [0005](0005-tiered-lookup.md) | A tiered lookup, kept current | Accepted |
| [0006](0006-mathlib-at-physlib-pin.md) | Mathlib at Physlib's pin, and two releases kept | Accepted |
| [0007](0007-ranked-lookup.md) | A ranked lookup, with a larger model and trained trees | Accepted |
| [0008](0008-frontier-and-its-pins.md) | PhyslibFrontier indexed, Physlib and Mathlib at its pins, Physlib Alpha off | Accepted |
| [0009](0009-hugging-face-publishing.md) | The index and the trees published on Hugging Face | Accepted |
| [0010](0010-hugging-face-without-tags.md) | The Hugging Face index without tags | Proposed |

`tests/unit/test_adrs.py` checks that this table matches the files.

## Writing one

Name the file `NNNN-short-title.md`, using the next free number, and add it to the index. Start with this header:

```markdown
# ADR NNNN: Title

- **Status:** Proposed
- **Date:** YYYY-MM-DD
- **Deciders:** PhysRAG maintainers
- **Drafted by:** who wrote the draft
- **Specification:** the sections it settles
```

Then write these sections, in this order:
- `## Context`: the problem, the constraints and the facts, with sources;
- `## Decision`: the choice;
- `## Options considered`;
- `## Consequences`.

Keep facts and estimates apart. Cite a source for every fact. Mark every unmeasured figure as an estimate, and say how it will be measured.
