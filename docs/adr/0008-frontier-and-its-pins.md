# ADR 0008: PhyslibFrontier indexed, Physlib and Mathlib at its pins, Physlib Alpha off

- **Status:** Accepted
- **Date:** 2026-12-30
- **Deciders:** PhysRAG maintainers
- **Drafted by:** Claude (agent), for maintainer review, from the maintainer's request of 30 December 2026 to add Frontier and keep Alpha off
- **Specification:** §4.2, §8.1

## Context

- **PhysRAG's main users are agents writing PhyslibFrontier,** such as Frontier's Writer. They build against the Physlib and Mathlib commits Frontier's `lake-manifest.json` pins, and they can't import Physlib Alpha.
- **Frontier wasn't indexed,** so an agent couldn't find declarations already in Frontier.
- **Physlib was read at its newest commit** ([ADR 0006](0006-mathlib-at-physlib-pin.md)). On 30 December 2026 Frontier pinned Physlib `936d36f9f48a` (23 December), 44 commits behind the indexed `cd4d4e0bf505`. A hit added in those commits doesn't exist in a Frontier build. Mathlib's pin was the same in both: `58f6e1abecd1`.
- **Alpha hits** can't be imported by the Writer, and fill part of every answer.

## Decision

Changes ADR 0006's decision 1. Its decision 2, two releases kept, stands.

1. **PhyslibFrontier is a source** (`frontier`), from its GitHub mirror `physlib-community/PhyslibFrontier_mirror`, to which every change merged in Gerrit is pushed. It is the first library a lookup shows, then Physlib, then Mathlib.
2. **Physlib and Mathlib at Frontier's pins.** Each rebuild reads Frontier's newest commit, and Physlib and Mathlib at the commits Frontier's `lake-manifest.json` pins at that commit, with the same checks on their URLs as before.
3. **A library can be switched off** with `enabled: false` in `config/lookup.yaml`. Its rows stay in the index but are never served, and `physrag quality` leaves out its queries and says how many. **Physlib Alpha is off** in the committed order.

## Options considered

- **Physlib at its newest commit,** as before. More current, but can name declarations a Frontier build lacks. Rejected for the same reason ADR 0006 rejected Mathlib's newest.
- **Remove Alpha from the registry.** Simpler, but loses the feature for other uses. Not chosen.
- **Alpha out of the index.** Saves space, but switching it on again would need a rebuild. Not chosen.

## Consequences

- **Physlib lags its newest commit** by however far Frontier's pin lags, a week on 30 December 2026.
- **A rebuild fails, and publishes nothing,** if Frontier can't be resolved or its manifest names no Physlib or Mathlib on GitHub. The last index stays in use.
- **The ranked lookup's trees** were trained before Frontier was indexed. They score Frontier hits with the same signals as any library's; that hasn't been measured.
- **Frontier's trust setting** (`source: approved`, `execution: isolated`) is set like Physlib's. The trust policy is the maintainer's to confirm (SPECIFICATION §9.2).
- **Pending changes in Gerrit aren't indexed,** only merged ones. An agent's own unmerged work is not in the index.
