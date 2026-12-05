"""Declarations as the dense index embeds them: representation v1.

Declarations are found the way baseline A finds them, by reading source text without
elaborating it. Each becomes one text:

1. its kind and full name;
2. the name split into words: ``poissonBracket_comm`` gives ``poisson bracket comm``;
3. its module;
4. its doc comment, if it has one;
5. its statement: the header up to the first ``:=``, ``where``, pattern-matching arm or
   blank line.

Whitespace collapses and control characters become spaces. The statement is cut to
``MAX_STATEMENT_CHARS``, and the doc comment to ``MAX_DOC_CHARS``; the model's tokenizer
truncates further. Doc comments come first because the queries are mostly English.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from physrag.benchmark.baseline_a import declarations
from physrag.benchmark.common import clean
from physrag.registry.models import Source

REPRESENTATION: Final = {"id": "declaration-text", "version": 1}
MAX_DOC_CHARS: Final = 1500
MAX_STATEMENT_CHARS: Final = 1500
_STATEMENT_END: Final = re.compile(r":=|\bwhere\b|\n[ \t]*\||\n[ \t]*\n")
_DOC: Final = re.compile(r"/--(.*?)-/", re.DOTALL)
_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_SEPARATORS: Final = re.compile(r"[\W_]+")


@dataclass(frozen=True, slots=True)
class Record:
    source: str
    path: str
    line: int
    kind: str
    name: str
    module: str
    doc: str
    statement: str

    def text(self) -> str:
        """Representation v1 of the declaration."""
        parts = [f"{self.kind} {self.name}".strip(), name_words(self.name), self.module]
        parts += [self.doc, self.statement]
        return "\n".join(part for part in parts if part)

    def to_json(self) -> list[object]:
        """What an index keeps for each row: enough to show and find the declaration."""
        return [self.source, self.path, self.line, self.kind, self.name]


def name_words(name: str) -> str:
    """The name's words, lower-cased: namespaces, camel case and underscores split."""
    return " ".join(_SEPARATORS.split(_CAMEL.sub(" ", name).casefold())).strip()


def module_name(source: Source, path: str) -> str:
    """``Physlib/Mechanics/Basic.lean`` is module ``Physlib.Mechanics.Basic``."""
    prefix = f"{source.subdirectory}/" if source.subdirectory else ""
    return path.removeprefix(prefix).removesuffix(".lean").replace("/", ".")


def records(source: Source, path: str, text: str) -> list[Record]:
    """Each declaration in the file, with its doc comment and statement."""
    lines = text.split("\n")
    found = declarations(text)
    ends = [declaration.start for declaration in found[1:]] + [len(lines)] * bool(found)
    module = clean(module_name(source, path), 300)
    shown_path = clean(path, 300)
    result: list[Record] = []
    for declaration, end in zip(found, ends, strict=True):
        header = declaration.line - 1
        doc = _DOC.search("\n".join(lines[declaration.start : header]))
        body = "\n".join(lines[header:end])
        cut = _STATEMENT_END.search(body)
        statement = body[: cut.start()] if cut else body
        result.append(
            Record(
                source=source.id,
                path=shown_path,
                line=declaration.line,
                kind=declaration.kind,
                name=declaration.name,
                module=module,
                doc=clean(doc[1], MAX_DOC_CHARS) if doc else "",
                statement=clean(statement, MAX_STATEMENT_CHARS),
            )
        )
    return result
