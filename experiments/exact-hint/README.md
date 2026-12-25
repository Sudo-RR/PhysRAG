# Would telling the Writer about `exact?` help?

Status: proposed. The plan below was committed before any result.

**Question:** `find_declaration` matches words, and `exact?` matches types. Should the agent be told to try `exact?` when a search misses and its goal is already in Lean?

**Step 1, no AI: can `exact?` do what search can't?**

- **Goals:** every one-line `exact lemma ...` step in PhyslibFrontier at `9e0e69f` whose lemma is a named declaration of Mathlib, Physlib or Frontier, by the pattern in [goals.py](goals.py): 110 steps in 69 files. A step whose original file does not compile in the sandbox is dropped and counted.
- **Search:** `find_declaration` with the goal as Lean prints it. A hit is the lemma the author used, in the ten shown.
- **`exact?`:** put in the step's place, in a copy of the file cut off after that proof. A hit is any term that closes the goal. Tried with the file's own imports, and again with all of Mathlib imported. Limit 10 minutes.
- **Where:** the Writer's own Docker sandbox on GitHub's runners, two at a time on 4 cores.

**Rule, fixed in advance:** go on to step 2 only if, with either set of imports, `exact?` closes at least 30% of the goals search missed, with a median wait of at most 60 seconds over all goals. Otherwise the hint is dropped.

**Step 2, only then:** the hint against no hint with free models, counting tokens, with its own plan.

**Known biases**

- For `exact?`: the author's file already imports the lemma it needs. An agent's may not; importing all of Mathlib tests part of that.
- For `exact?`: these steps are ones a single lemma closes. Many real goals are not.
- Against search: a printed goal is a poor query. An agent would often write a better one, and can search before it has a goal at all.
- The two hits are not the same thing: `exact?` may close a goal with another lemma, which is fine for a proof.
