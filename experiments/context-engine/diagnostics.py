"""Diagnostics 1 and 2 of GAPS.md, on the frozen V1 index and the tuning queries.

    python diagnostics.py REPO V1_STORE TUNING_VECTORS OUT.json

1. Where answers are lost, by query file and by query form: in the top 10, in the best 200
   but not the top 10 (ordering loss), or not in the best 200 (candidate loss). The form is
   set by fixed rules on the query text, written before looking at results: "name" (one
   token that looks like an identifier), "formal" (has mathematical symbols or LaTeX), or
   "prose".
2. A BM25 channel over declaration-name words (the name split on dots, underscores and case
   changes), per library, with no dictionary: its recall@200 alone, and the recall of the
   union of the dense best 200 with BM25's best 50 or 200.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from evaluate import FILES, Side, show

from physrag.dense.records import name_words
from physrag.lookup.quality import load_known_answers

K1, B = 1.2, 0.75
_FORMAL = re.compile(r"[=≤≥<>∀∃→↔∑∏∫√∈∉⊆⊂∩∪¬∧∨^·×⁻⁰¹²³₀₁₂ℝℕℤℚℂ\\$|]")  # noqa: RUF001
_IDENT = re.compile(r"^[A-Za-z][\w'.]*$")
_WORD = re.compile(r"[a-z0-9]+")


def form(text: str) -> str:
    if _IDENT.match(text.strip()) and (
        "." in text or "_" in text or re.search(r"[a-z][A-Z]", text)
    ):
        return "name"
    return "formal" if _FORMAL.search(text) else "prose"


class Bm25:
    """BM25 over each row's name words, kept per library."""

    def __init__(self, names: list[str], rows: np.ndarray) -> None:
        self.rows = rows
        postings: dict[str, list[int]] = defaultdict(list)
        lengths = np.zeros(len(rows), dtype=np.float32)
        for j, row in enumerate(rows.tolist()):
            words = _WORD.findall(name_words(names[row]).lower())
            lengths[j] = len(words)
            for word, count in Counter(words).items():
                postings[word].append(j * 256 + min(count, 255))
        n = len(rows)
        self.norm = K1 * (1 - B + B * lengths / max(float(lengths.mean()), 1.0))
        self.postings = {}
        for word, entries in postings.items():
            arr = np.array(entries, dtype=np.int64)
            idf = np.log(1 + (n - len(arr) + 0.5) / (len(arr) + 0.5))
            self.postings[word] = (arr // 256, (arr % 256).astype(np.float32), float(idf))

    def top(self, text: str, k: int) -> list[int]:
        scores = np.zeros(len(self.rows), dtype=np.float32)
        for word in set(_WORD.findall(text.lower())):
            entry = self.postings.get(word)
            if entry is None:
                continue
            at, tf, idf = entry
            scores[at] += idf * tf * (K1 + 1) / (tf + self.norm[at])
        hit = np.flatnonzero(scores > 0)
        if len(hit) == 0:
            return []
        kk = min(k, len(hit))
        best = hit[np.argpartition(-scores[hit], kk - 1)[:kk]]
        best = best[np.lexsort((best, -scores[best]))]
        return self.rows[best].tolist()


def main() -> None:
    repo, store, vectors_path, out = (
        Path(sys.argv[1]),
        Path(sys.argv[2]),
        Path(sys.argv[3]),
        Path(sys.argv[4]),
    )
    side = Side(repo, store)
    vectors = np.load(vectors_path)
    queries = [
        (file, known)
        for file in FILES
        for known in load_known_answers(repo / file, side.order)
        if not known.held_out
    ]
    if len(vectors) != len(queries):
        raise SystemExit("query vectors do not match the tuning queries")
    bm25 = {lib: Bm25(side.names, rows) for lib, rows in side.lib_rows.items()}
    per = []
    for i, (file, known) in enumerate(queries):
        answers = set(known.answers)
        dense = side.rank(vectors[i], known.library)
        lexical = bm25[known.library].top(known.query, 200)

        def first(ranked: list[int], answers: set[str] = answers) -> int | None:
            return next((p for p, r in enumerate(ranked, 1) if side.names[r] in answers), None)

        d, b = first(dense), first(lexical)
        per.append(
            {
                "file": Path(file).stem,
                "id": known.id,
                "form": form(known.query),
                "dense": d,
                "bm25": b,
                "union50": d is not None or (b is not None and b <= 50),
                "union200": d is not None or b is not None,
            }
        )
    table: dict[str, dict[str, int]] = {}
    for q in per:
        for key in ("all", f"file {q['file']}", f"form {q['form']}"):
            t = table.setdefault(key, Counter())
            t["n"] += 1
            d = q["dense"]
            t["top10"] += bool(d and d <= 10)
            t["ordering loss"] += bool(d and d > 10)
            t["candidate loss"] += d is None
            t["bm25 recall@200"] += q["bm25"] is not None
            t["bm25 top10"] += bool(q["bm25"] and q["bm25"] <= 10)
            t["rescued by bm25@50"] += d is None and q["union50"]
            t["rescued by bm25@200"] += d is None and q["union200"]
    for key in sorted(table, key=lambda k: (k != "all", k)):
        t = table[key]
        show(
            f"{key:24} n {t['n']:4}  top10 {t['top10']:4}  ordering-loss {t['ordering loss']:4}  "
            f"candidate-loss {t['candidate loss']:4}  | bm25 R@200 {t['bm25 recall@200']:4} "
            f"top10 {t['bm25 top10']:4}  rescued @50 {t['rescued by bm25@50']:3} "
            f"@200 {t['rescued by bm25@200']:3}"
        )
    out.write_text(json.dumps({"table": table, "queries": per}, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
