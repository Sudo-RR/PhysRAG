# Can the Writer be warned when a new lemma restates an old one?

Status: proposed. The plan below was committed before any Lean result.

**Question:** the issue asks for fewer redundant definitions. When a change adds a lemma, can an automatic check, with no AI, name the existing lemma it restates?

**How common it is.** Frontier's public reviews, read on 25 December 2026: 539 changes and 757 code reviews. Reviewers named an existing duplicate in a handful of them, and five merged clean-ups later deleted duplicates that review had let through. A clean-up or a reviewer names the pair for 11 declarations: [known.tsv](known.tsv). They were picked by reading, not by a rule, so more may exist.

**Text search alone isn't enough.** With the new declaration's conclusion as the query, `find_declaration`'s ranking has the existing one in its first five for 5 of 11, and always shows five of something. It misses special cases, such as a bilinear map's `map_add₂` restated for the Minkowski product.

**The check:** put `by exact?` in place of the new lemma's proof, with all of Mathlib and Physlib imported. If one existing lemma proves it, name that lemma.

**Rule, fixed in advance.** Build it, as advice that never blocks a change, only if:

1. it names some existing lemma for at least 5 of the 11 known duplicates (one is a definition, which it cannot check, and counts as missed);
2. it flags at most 10% of the lemmas in PhyslibFrontier at `9e0e69f`, all of which passed review;
3. the median file takes at most 2 minutes.

A lemma is flagged if `exact?` closes it with a term that uses anything but `rfl`, its own hypotheses, and the general lemmas about `=`, `↔` and `∧` listed as `GENERAL` in [check.py](check.py). A flag on a merged lemma is not always a false alarm: some may be duplicates nobody has noticed. All count against rule 2.

Everything runs in the Writer's Docker sandbox on GitHub's runners, each known duplicate at the commit or patch set that introduced it.

## Result, 25 December 2026: not built

[Run 51852923079](https://github.com/Sudo-RR/PhysRAG/actions/runs/51852923079), every verdict in [results.jsonl](results.jsonl).

| Rule | Asked for | Found |
|---|---|---|
| 1. Known duplicates | at least 5 of 11 | **3 of 11**: `minkowskiProduct_add_left`, `minkowskiProduct_sub_left` and `finrank_homogeneousPolynomialRepresentation`, each with the right lemma named |
| 2. Merged lemmas flagged | at most 10% | 173 of 1,484, **11.7%**; of the 1,308 that got a verdict, 13.2% |
| 3. Median file | at most 2 minutes | 93 seconds; the 90th percentile is 12 minutes, and three files hit the 25-minute limit |

**Rule 2 is measured on part of Frontier:** 174 of 245 files. Three of the twelve jobs lost their machine and with it their logs. A fourth stopped on a line of Lean output that was cut short, which the script did not allow for. Seven files gave no full answer (time limit, or killed). None was rerun, since rule 1 had already failed on jobs that all finished. `hasDerivAt_exp_ofReal_mul` counts as missed, but was not really tested: at that commit Mathlib and Physlib cannot be imported together.

Seen afterwards, so not part of the rule:

- 151 of the 173 flags use `rfl`: the lemma holds by definition, and `exact?` wraps that in an unrelated lemma. Without them 22 are left, 1.5%. The three known duplicates stay.
- Read by name and suggestion only, those 22 are mostly a structure's field restated on purpose or a deliberate special case. None is a clear unnoticed duplicate.
- Searching for the conclusion as text finds different ones: 5 of the 11 in the first five, only one of them also caught by `exact?`. Together, 7.

**Done instead:** the Writer's instructions now say to search for a lemma's conclusion before adding it. Whether agents do, and whether they duplicate less, is not measured.
