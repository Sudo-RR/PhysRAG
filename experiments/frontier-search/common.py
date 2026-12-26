"""What the scripts here share: JSON files, output, name words and hash order."""

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SEPARATORS = re.compile(r"[\W_]+")
FORMS = ("meaning", "name", "type")


def load(path: Path) -> Any:
    return json.loads(path.read_text("utf8"))


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False), "utf8")


def say(*parts: object) -> None:
    sys.stdout.write(" ".join(map(str, parts)) + "\n")
    sys.stdout.flush()


def words(text: str) -> str:
    """Lower-case words: camel case, underscores and punctuation split."""
    return " ".join(_SEPARATORS.split(_CAMEL.sub(" ", text))).casefold().strip()


def fuse(*lists: list[int]) -> list[int]:
    """Reciprocal rank fusion."""
    score: dict[int, float] = {}
    for hits in lists:
        for rank, row in enumerate(hits):
            score[row] = score.get(row, 0) + 1 / (60 + rank)
    return sorted(score, key=lambda row: -score[row])


def order(salt: str, name: str) -> str:
    """A fixed pseudo-random order."""
    return hashlib.sha256(f"{salt}:{name}".encode()).hexdigest()
