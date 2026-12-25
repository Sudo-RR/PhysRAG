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
