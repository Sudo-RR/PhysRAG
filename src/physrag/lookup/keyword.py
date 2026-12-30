"""Keyword search over an index's texts, joined to the search by meaning (``--combined``).

BM25 with SQLite's FTS5, over each declaration's name and the text the index embedded for it.
The index is made in memory from the dense index's own checked texts, and is never written.
experiments/leanexplore-bench holds the measurement that chose these settings.
"""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING, Final

from physrag.lookup.order import MAX_PER_LIBRARY

if TYPE_CHECKING:
    from physrag.lookup.engine import Lookup

DEPTH: Final = MAX_PER_LIBRARY
"""How many of a library's best rows each search gives, and how many are kept once joined."""
NAME_WEIGHT: Final = 3.0
RRF: Final = 60
"""The usual constant of reciprocal rank fusion."""

_WORD: Final = re.compile(r"[A-Za-z][a-z]*|[A-Z]+(?![a-z])|\d+|[^\sA-Za-z\d_.()\[\]{},:]")


def _terms(text: str) -> list[str]:
    """The words, name parts, digits and symbols of a text. Each is written in hex, so that
    SQLite indexes symbols too and a query can hold no query syntax."""
    return ["x" + part.lower().encode().hex() for part in _WORD.findall(text)]


def _whole(name: str) -> str:
    return "n" + name.lower().encode().hex()


class KeywordIndex:
    """BM25 over ``(row, name, text)``, with SQLite's k1 = 1.2 and b = 0.75."""

    def __init__(self, rows: Iterable[tuple[int, str, str]]) -> None:
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute(
            "CREATE VIRTUAL TABLE d USING fts5(name, body, content='', tokenize='ascii')"
        )
        self._db.executemany(
            "INSERT INTO d(rowid, name, body) VALUES (?, ?, ?)",
            (
                (row, " ".join([*_terms(name), _whole(name)]), " ".join(_terms(text)))
                for row, name, text in rows
            ),
        )

    def scored(self, query: str, limit: int) -> list[tuple[int, float]]:
        """The best ``limit`` rows that share a word with the query, best first, each with
        its BM25 score, higher for a better match."""
        wanted = " OR ".join(sorted({*_terms(query), *map(_whole, query.split())}))
        found = self._db.execute(
            "SELECT rowid, -bm25(d, ?, 1.0) FROM d WHERE d MATCH ? "
            "ORDER BY bm25(d, ?, 1.0), rowid LIMIT ?",
            (NAME_WEIGHT, wanted, NAME_WEIGHT, limit),
        )
        return [(int(row), float(score)) for row, score in found]

    def best(self, query: str) -> list[int]:
        """The best :data:`DEPTH` rows that share a word with the query, best first."""
        wanted = " OR ".join(sorted({*_terms(query), *map(_whole, query.split())}))
        found = self._db.execute(
            "SELECT rowid FROM d WHERE d MATCH ? ORDER BY bm25(d, ?, 1.0), rowid LIMIT ?",
            (wanted, NAME_WEIGHT, DEPTH),
        )
        return [int(row) for (row,) in found]


def described(row: int, text: str, descriptions: Mapping[int, str]) -> str:
    """The row's text, after its description if it has one."""
    told = descriptions.get(row)
    return text if told is None else f"{told}\n{text}"


def keyword_indexes(lookup: Lookup, descriptions: Mapping[int, str]) -> Mapping[str, KeywordIndex]:
    """A keyword index of each library's declarations and their descriptions, by library ID."""
    index = lookup.index
    return {
        library.id: KeywordIndex(
            (row, str(index.rows[row][4]), described(row, index.text(row), descriptions))
            for low, high in lookup.spans(library.id)
            for row in range(low, high)
        )
        for library in lookup.order.libraries
    }


def fuse(*rankings: Sequence[int]) -> list[int]:
    """The first :data:`DEPTH` rows of the rankings by reciprocal rank fusion."""
    score: dict[int, float] = defaultdict(float)
    for rows in rankings:
        for place, row in enumerate(rows, 1):
            score[row] += 1 / (RRF + place)
    return sorted(score, key=lambda row: (-score[row], row))[:DEPTH]
