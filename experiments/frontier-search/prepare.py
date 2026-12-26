"""Write the corpus and the queries that every arm shares. Usage: python prepare.py WORK_DIR

Corpus: what a Writer can import at Frontier's pins (Mathlib, the Physlib root, PhyslibFrontier).
Mathlib declarations whose text the frozen PhysRAG index lacks are left out of every arm, so that
they need no new vectors.
"""

import csv
import sys
from pathlib import Path

from common import FORMS, load, order, save, say

DOCSTRINGS = 300
MIN_USES = 3

work = Path(sys.argv[1])
frozen = {row[7] for row in load(work / "records-mathlib-frozen.json")}
rows, dropped = [], 0
for lib in ("mathlib", "physlib", "frontier"):
    for path, line, kind, name, module, doc, statement, text in load(work / f"records-{lib}.json"):
        if lib == "mathlib" and text not in frozen:
            dropped += 1
        else:
            rows.append([lib, name, path, line, kind, doc, statement, module, text])
names = {row[1] for row in rows}
targets = load(work / "targets.json")

queries = []
written = Path(__file__).with_name("queries.tsv").read_text("utf8").splitlines()[1:]
table = list(csv.reader(written, delimiter="\t", quoting=csv.QUOTE_NONE))
if [row[0] for row in table] != targets["sample"] or not names.issuperset(targets["sample"]):
    sys.exit("queries.tsv doesn't match the sampled targets, or the corpus lacks one")
for target, meaning, name, statement, grep, loogle in table:
    for form, query in zip(FORMS, (meaning, name, statement), strict=True):
        queries.append(
            {"set": form, "query": query, "answers": [target], "grep": grep, "loogle": loogle}
        )
docs = {row[1]: row[5] for row in rows if row[0] == "frontier" and row[5]}
chosen = 0
for name in sorted(docs, key=lambda n: order("frontier-docs-v1", n)):
    answers = [a for a in targets["uses"].get(name, []) if a in names]
    if len(answers) >= MIN_USES and chosen < DOCSTRINGS:
        chosen += 1
        queries.append(
            {"set": "docstring", "query": docs[name][:1000], "answers": answers, "self": name}
        )
save(work / "corpus.json", rows)
save(work / "queries.json", queries)
say("corpus", len(rows), "| Mathlib rows dropped", dropped, "| queries", len(queries))
