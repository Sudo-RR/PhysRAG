# Can a search tell that a ticket's topic is already in Physlib?

Status: plan and labels written on 2026-12-26, before any ticket was scored.

**Tickets.** All 23 in PhyslibFrontier at `3464218`: 18 directions and 5 questions.
**Library.** Physlib, PhyslibAlpha and QuantumInfo at `936d36f`, one text per file: its path and overview.

**Labels** (`labels.tsv`). Set by an agent from word searches and the files' overviews, before scoring.
A maintainer hasn't confirmed them.
- `covered`: most of the ticket's named objects exist. `started`: a file is on the topic, but the main results are missing.
- `new`: nothing on the topic was found.

**Control.** Four questions are finished in PhyslibFrontier. Each should look new against the library, and already
done once PhyslibFrontier's files are added. Those files were written from the tickets, so they are easier to match.

**Methods.** Words (TF-IDF cosine), meaning (bge-small-en-v1.5, the mean over the ticket's sentences of the best
file) and both (the mean of the two, each standardised over all the ticket scores).

**Pass marks.**
1. *Finding:* a labelled file is in the top 5 for at least 80% of the 14 cases that have one
   (1 covered, 9 started, 4 finished).
2. *Holding a ticket:* a cut-off that catches all 5 done cases (1 covered, 4 finished) holds at most 20% of the 13 new ones.
   The cut-off is chosen on the same tickets, so this flatters the method.

## Result, 26 December 2026

Every score is in [scores.json](scores.json); `python3 -I check.py report scores.json` prints the table.

| | Labelled file in top 5 (needed 12 of 14) | New tickets held (at most 2 of 13) | Started tickets also held |
|---|---|---|---|
| words | 10 | 0 | 2 of 9 |
| meaning | **12** | 0 | 3 of 9 |
| both | 11 | 0 | 1 of 9 |

Meaning passes both marks. Words and both pass only the second. No method was named in advance as the one to use.

- Against the library alone, `linearised-gravity` scores highest of the 23 by both; its top file is Alpha's `EinsteinCurv.lean`.
- Only that one done case is real. The other four are the control, whose files were written from their tickets.
- By meaning the lowest done case and the highest new one are 0.016 apart, so no cut-off is settled by this.
- A high score means "same topic", not "done". Alpha's Linearized folder defines the ticket's objects, but has no theorem
  that the curvature is gauge invariant and none that gives the wave equation. A person must read the list.
- The two misses by meaning are thin overlaps: the Poincaré group's definition, and a Wick expansion for quasi-free states.
