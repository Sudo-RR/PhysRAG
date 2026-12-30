"""The ranked lookup: a learned ranker over several searches (experiments/close-gap).

For each library it gathers candidates from the search by meaning, the keyword search, the
larger model's search by meaning if the index holds its vectors, and their fusion as
``--combined`` makes it. Small decision trees, trained elsewhere and loaded from files, then
choose :data:`CHOSEN` of them for the reranker, and order those from everything, the
reranker's scores included. The trees see only numbers about each candidate, never which
declaration it is.

:func:`signals` is the one definition of those numbers, for serving and for training alike.
"""

from __future__ import annotations

import importlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, Protocol

import numpy as np
from numpy.typing import NDArray

from physrag.dense.records import name_words, statement_of

FORMAT: Final = 1
EACH: Final = 100
"""Candidates from each search."""
KEYWORD_SCORED: Final = 1000
"""Rows the keyword search scores, so a candidate from elsewhere still has its score."""
CHOSEN: Final = 30
LONGEST: Final = 120
"""Tokens of a query or statement compared in order."""
MISSING: Final = float("nan")
KINDS: Final = ("theorem", "lemma", "def", "abbrev", "instance", "structure", "class", "inductive")
GREEK: Final = frozenset("αβγδεζηθικμνξπρστφχψω")
_WORD: Final = re.compile(r"[A-Za-z][a-z]*|[A-Z]+(?![a-z])|\d+|[^\sA-Za-z\d_.()\[\]{},:]")
_FORMAL: Final = re.compile(r"[∀∃→↔≤≥≠∈∉⊆∑∏λ⊢=<>+*^]|:=")
_NAME_LIKE: Final = re.compile(r"[._]|[a-z][A-Z]")
SEARCHES: Final = ("meaning", "words", "large", "fused")
SECOND: Final = ("chosen_rank", "chosen_score", "read_rank", "read_score", "read_gap")


class RankerError(Exception):
    """The ranker's files are missing, damaged or of another format."""


def terms(text: str) -> set[str]:
    return {part.lower() for part in _WORD.findall(text)}


def ordered(text: str) -> list[str]:
    """Words and symbols in order, a short name such as a variable written as `v`."""
    found = []
    for piece in _WORD.findall(text)[:LONGEST]:
        short = len(piece) <= 2 and piece[0].isalpha() and not piece.isupper()
        found.append("v" if short or piece in GREEK else piece.lower())
    return found


def share(part: set[str], of: set[str]) -> float:
    return len(part & of) / len(of) if of else 0.0


@dataclass(frozen=True, slots=True)
class Candidate:
    """What the ranker reads of one row."""

    row: int
    name: str
    kind: str
    text: str
    description: str | None
    uses: tuple[float, float]
    """:func:`physrag.dense.uses.log_uses` of the row, or zeros."""


@dataclass(frozen=True, slots=True)
class Searches:
    """Each search's ranking of a library's rows, best first, and its scores."""

    meaning: Sequence[int]
    words: Sequence[tuple[int, float]]
    large: Sequence[tuple[int, float]]
    fused: Sequence[int]
    cosine: Mapping[int, float]
    """The search by meaning's similarity, for every candidate."""
    large_cosine: Mapping[int, float]
    """The larger model's similarity, for every candidate; empty without its vectors."""

    def pool(self) -> list[int]:
        rows = [*self.fused, *self.meaning[:EACH], *(r for r, _ in self.words[:EACH])]
        return list(dict.fromkeys([*rows, *(r for r, _ in self.large[:EACH])]))


def _place(rows: Sequence[int]) -> dict[int, float]:
    return {row: float(at) for at, row in enumerate(rows, 1)}


def signals(
    query: str, searches: Searches, candidates: Sequence[Candidate]
) -> dict[str, NDArray[np.float64]]:
    """The first trees' numbers for each candidate, by column name."""
    asked, asked_order = terms(query), ordered(query)
    asked_pairs = set(pairwise(asked_order))
    asked_words = name_words(query).split()
    plain = query.split()
    name_like = float(len(plain) == 1 and bool(_NAME_LIKE.search(plain[0])))
    formal = float(bool(_FORMAL.search(query)))
    symbols = sum(not c.isascii() or c in "=<>+*^|" for c in query) / max(len(query), 1)
    inside: Counter[str] = Counter()
    for found in candidates:
        pieces = found.name.split(".")
        inside.update(".".join(pieces[:end]) for end in range(1, len(pieces)))
    places = {
        "meaning": _place(searches.meaning),
        "words": _place([r for r, _ in searches.words]),
        "large": _place([r for r, _ in searches.large]),
        "fused": _place(searches.fused),
    }
    keyword = dict(searches.words)
    columns: dict[str, list[float]] = {}

    def put(column: str, value: float) -> None:
        columns.setdefault(column, []).append(float(value))

    for found in candidates:
        row = found.row
        for label in SEARCHES:
            put(f"{label}_rank", places[label].get(row, MISSING))
        put("cosine", searches.cosine.get(row, MISSING))
        put("large_cosine", searches.large_cosine.get(row, MISSING))
        put("keyword_score", keyword.get(row, MISSING))
        statement = statement_of(found.text)
        said = ordered(statement)
        in_name = terms(found.name)
        last = found.name.rsplit(".", 1)[-1]
        in_statement = terms(statement)
        told = terms(found.description or "")
        put("asked_in_name", share(in_name, asked))
        put("name_in_asked", share(asked, in_name))
        put("last_in_asked", share(asked, terms(last)))
        put("asked_in_statement", share(in_statement, asked))
        put("statement_in_asked", share(asked, in_statement))
        put("asked_in_description", share(told, asked) if found.description else MISSING)
        put("description_in_asked", share(asked, told) if found.description else MISSING)
        put("named_in_query", any(word.strip("`,.?") == found.name for word in plain))
        put("last_named", any(word.strip("`,.?()") == last for word in plain))
        put("inside", inside[found.name])
        put("name_parts", found.name.count(".") + 1)
        put("statement_length", len(statement))
        put("described", found.description is not None)
        put("kind", KINDS.index(found.kind) if found.kind in KINDS else len(KINDS))
        put("uses_full", found.uses[0])
        put("uses_last", found.uses[1])
        put("statement_order", SequenceMatcher(None, asked_order, said, autojunk=False).ratio())
        put(
            "statement_pairs",
            len(asked_pairs & set(pairwise(said))) / len(asked_pairs) if asked_pairs else 0.0,
        )
        put(
            "name_order",
            SequenceMatcher(
                None, asked_words, name_words(found.name).split(), autojunk=False
            ).ratio(),
        )
        put("query_words", len(plain))
        put("query_symbols", symbols)
        put("query_goal", "⊢" in query)
        put("query_question", query.rstrip().endswith("?"))
        put("query_dotted", any("." in word.strip(".") for word in plain))
        put("query_name_like", name_like)
        put("query_formal", formal)
    made = {column: np.asarray(values, dtype=np.float64) for column, values in columns.items()}
    for column in ("cosine", "large_cosine", "keyword_score", "uses_last"):
        values = made[column]
        best = np.nanmax(values) if len(values) and not np.all(np.isnan(values)) else MISSING
        made[f"{column}_gap"] = best - values
    return made


def second_signals(
    first: Mapping[str, NDArray[np.float64]], chosen: NDArray[np.float64], read: Sequence[float]
) -> dict[str, NDArray[np.float64]]:
    """The second trees' numbers, for the chosen candidates in the first trees' order: the
    first trees' numbers, their rank and score, and the reranker's rank, score and gap."""
    scores = np.asarray(read, dtype=np.float64)
    rank = np.empty(len(scores))
    rank[np.argsort(-scores, kind="stable")] = np.arange(1, len(scores) + 1)
    return {
        **first,
        "chosen_rank": np.arange(1, len(chosen) + 1, dtype=np.float64),
        "chosen_score": chosen,
        "read_rank": rank,
        "read_score": scores,
        "read_gap": (scores.max() if len(scores) else 0.0) - scores,
    }


class _Booster(Protocol):
    def predict(self, data: Any) -> Any: ...

    def feature_name(self) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class Ranker:
    """The two sets of trees, each with the columns it reads in order."""

    choose: _Booster
    order: _Booster
    id: str

    @staticmethod
    def load(folder: Path) -> Ranker:
        """The trees in ``folder``: ``choose.txt``, ``order.txt`` and ``ranker.json``, which
        names their format. Loading needs LightGBM, of the ``dense`` extra."""
        try:
            about = json.loads((folder / "ranker.json").read_text(encoding="utf-8"))
            if not isinstance(about, dict) or about.get("format") != FORMAT:
                raise RankerError(f"{folder.as_posix()}: not ranker format {FORMAT}")
            # LightGBM ships no type information, so it is imported untyped.
            booster = importlib.import_module("lightgbm").Booster
            choose = booster(model_str=(folder / "choose.txt").read_text(encoding="utf-8"))
            order = booster(model_str=(folder / "order.txt").read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RankerError(f"{folder.as_posix()}: {error}") from error
        return Ranker(choose, order, str(about.get("id", folder.name)))

    @staticmethod
    def matrix(
        columns: Mapping[str, NDArray[np.float64]], names: Sequence[str]
    ) -> NDArray[np.float64]:
        missing = [name for name in names if name not in columns]
        if missing:
            raise RankerError(f"the trees read columns the lookup lacks: {missing}")
        return np.column_stack([columns[name] for name in names])

    def first(self, columns: Mapping[str, NDArray[np.float64]]) -> NDArray[np.float64]:
        names = self.choose.feature_name()
        return np.asarray(self.choose.predict(self.matrix(columns, names)), dtype=np.float64)

    def last(self, columns: Mapping[str, NDArray[np.float64]]) -> NDArray[np.float64]:
        names = self.order.feature_name()
        return np.asarray(self.order.predict(self.matrix(columns, names)), dtype=np.float64)


def ranked_inputs(
    index: Any, folder: Path | None, cache_dir: Path, threads: int | None
) -> dict[str, Any]:
    """What :meth:`physrag.lookup.engine.Lookup.find` needs for a ranked lookup on ``index``:
    the trees in ``folder``, each row's use signals, and the larger model, loaded at the first
    query, if the index holds its vectors. With no ``folder``, no trees: for training them."""
    from physrag.dense.commands import MODELS_CACHE, load_embedder
    from physrag.dense.models import LARGE_MODEL, MODELS
    from physrag.dense.uses import log_uses

    ranker = None if folder is None else Ranker.load(folder)
    names = [str(row[4]) for row in index.rows]
    uses = None if index.uses is None else log_uses(np.asarray(index.uses), names)
    large = None
    if index.large is not None:
        model = MODELS[LARGE_MODEL]
        if index.manifest["large"]["model"] != model.fingerprint():
            raise RankerError(f"{index.path.as_posix()} holds another larger model's vectors")
        loaded: list[Any] = []

        def large(query: str) -> Any:
            if not loaded:
                loaded.append(
                    load_embedder(model, cache_dir / MODELS_CACHE, model.max_tokens, 1, threads)
                )
            return loaded[0].embed([query], query=True)

    return {"ranker": ranker, "large": large, "uses": uses}
