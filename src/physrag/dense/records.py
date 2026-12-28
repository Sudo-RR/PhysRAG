"""Declarations as the dense index embeds them: representation v1, extraction v3.

**Extraction.** Declarations are found the way baseline A finds them, by reading source
text without elaborating it. Since extraction v2:
- declarations without a name, such as anonymous instances, are left out;
- the declarations that Mathlib's ``to_additive`` attribute makes are added
  (:mod:`physrag.dense.additive`), if another file of the source uses their name and no
  file declares it. Each points at the declaration it is made from.
Since extraction v3, a statement holds no comments, and doesn't end inside brackets, as in
``f (n := 1) = 0``, or at the ``:=`` of a ``let`` in it.

**Representation.** Each declaration becomes one text:

1. its kind and full name;
2. the name split into words: ``poissonBracket_comm`` gives ``poisson bracket comm``;
3. its module;
4. its doc comment, if it has one;
5. its statement: the header up to its ``:=``, ``where``, pattern-matching arm or
   blank line.

Whitespace collapses and control characters become spaces. The statement is cut to
``MAX_STATEMENT_CHARS``, and the doc comment to ``MAX_DOC_CHARS``; the model's tokenizer
truncates further. Doc comments come first because the queries are mostly English. An
additive declaration has its own doc comment if the attribute gives one, and otherwise
the original's in additive words; its statement is the original's in additive notation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Final

from physrag.benchmark.baseline_a import Declaration, declarations
from physrag.benchmark.common import clean
from physrag.dense import additive
from physrag.registry.models import Source

REPRESENTATION: Final = {"id": "declaration-text", "version": 1}
EXTRACTION: Final = {"id": "lean-source-text", "version": 3}
MAX_DOC_CHARS: Final = 1500
MAX_STATEMENT_CHARS: Final = 1500
_STATEMENT_END: Final = re.compile(r":=|\bwhere\b|\n[ \t]*\||\n[ \t]*\n")
_COMMENT: Final = re.compile(r"(?:\n[ \t]*)?(?:/-|--[^\n]*)")
_COMMENT_EDGE: Final = re.compile(r"/-|-/")
_LET: Final = re.compile(r"\b(?:let|have)I?\b")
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


def statement_of(text: str) -> str:
    """The statement in a text that :meth:`Record.text` made: its last line."""
    statement = text.rpartition("\n")[2]
    return f"{statement} …" if len(statement) == MAX_STATEMENT_CHARS else statement


def _without_comments(text: str) -> str:
    """``text`` without its comments, which nest. A line that holds only one goes whole, so
    it leaves no blank line, which would end a statement."""
    kept, at = [], 0
    while comment := _COMMENT.search(text, at):
        kept.append(text[at : comment.start()])
        at = comment.end()
        depth = 1 if comment[0].endswith("/-") and "--" not in comment[0] else 0
        while depth:
            edge = _COMMENT_EDGE.search(text, at)
            if edge is None:
                return "".join(kept)
            depth += 1 if edge[0] == "/-" else -1
            at = edge.end()
    return "".join([*kept, text[at:]])


def _opened(text: str) -> int:
    """How many more brackets ``text`` opens than it closes."""
    return sum(text.count(c) for c in "([{⦃") - sum(text.count(c) for c in ")]}⦄")


def _statement(body: str) -> str:
    """The declaration's header, without the ``:=`` or other mark that ends it."""
    body = _without_comments(body)
    at = opened = lets = 0
    for end in _STATEMENT_END.finditer(body):
        part = body[at : end.start()]
        at = end.end()
        opened += _opened(part)
        lets += len(_LET.findall(part))
        if end[0] == ":=" and lets:
            lets -= 1
        elif opened <= 0:
            return body[: end.start()]
        elif not end[0].strip():
            break  # a blank line: the brackets don't match, so they can't say where it ends
    else:
        if opened + _opened(body[at:]) <= 0:
            return body  # nothing ends it before the next declaration
    first = _STATEMENT_END.search(body)
    return body if first is None else body[: first.start()]


def name_words(name: str) -> str:
    """The name's words, lower-cased: namespaces, camel case and underscores split."""
    return " ".join(_SEPARATORS.split(_CAMEL.sub(" ", name).casefold())).strip()


def module_name(source: Source, path: str) -> str:
    """``Physlib/Mechanics/Basic.lean`` is module ``Physlib.Mechanics.Basic``."""
    prefix = f"{source.subdirectory}/" if source.subdirectory else ""
    return path.removeprefix(prefix).removesuffix(".lean").replace("/", ".")


def _records(
    source: Source, path: str, text: str, found: list[Declaration]
) -> list[tuple[Declaration, Record]]:
    """Each named declaration in ``found``, with its record."""
    lines = text.split("\n")
    ends = [declaration.start for declaration in found[1:]] + [len(lines)] * bool(found)
    module = clean(module_name(source, path), 300)
    shown_path = clean(path, 300)
    result: list[tuple[Declaration, Record]] = []
    for declaration, end in zip(found, ends, strict=True):
        if not declaration.name:
            continue
        header = declaration.line - 1
        doc = _DOC.search("\n".join(lines[declaration.start : header]))
        body = "\n".join(lines[header:end])
        record = Record(
            source=source.id,
            path=shown_path,
            line=declaration.line,
            kind=declaration.kind,
            name=declaration.name,
            module=module,
            doc=clean(doc[1], MAX_DOC_CHARS) if doc else "",
            statement=clean(_statement(body), MAX_STATEMENT_CHARS),
        )
        result.append((declaration, record))
    return result


def records(source: Source, path: str, text: str) -> list[Record]:
    """Each named declaration in the file, with its doc comment and statement."""
    return [record for _, record in _records(source, path, text, declarations(text))]


class SourceRecords:
    """The records of one source, read file by file. Once every file is in, ``all`` adds
    the additive declarations, which depend on the whole source: on the translations
    every file declares, and on the names every file uses."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self._files: list[list[Record]] = []
        self._by_name: dict[str, tuple[int, Record]] = {}
        self._tagged: list[tuple[int, Record, additive.Attribute]] = []
        self._commands: list[tuple[int, additive.Command]] = []
        self._used = additive.UsedNames()
        self.added = 0
        """How many additive declarations ``all`` added."""

    def add(self, path: str, text: str) -> None:
        """Read one file of the source."""
        number = len(self._files)
        found = declarations(text)
        pairs = _records(self.source, path, text, found)
        self._files.append([record for _, record in pairs])
        by_line = {declaration.line: record for declaration, record in pairs}
        for _, record in pairs:
            self._by_name.setdefault(record.name, (number, record))
        attributes = additive.file_attributes(text, found)
        for tagged in attributes.tagged:
            self._tagged.append((number, by_line[tagged.declaration.line], tagged.attribute))
        self._commands += [(number, command) for command in attributes.commands]
        self._used.add(number, text)

    def _resolve(self, written: str, scope: tuple[str, ...]) -> str:
        """The declaration a command names: the name in the innermost open namespace that
        the source declares, or the name as written."""
        written = written.removeprefix("_root_.")
        for keep in range(len(scope), 0, -1):
            name = ".".join([*scope[:keep], written])
            if name in self._by_name:
                return name
        return written

    def all(self) -> list[Record]:
        """Every record: each file's declarations, then the additive declarations made
        from them, in the order of their originals."""
        # (file where the additive declaration is made, file of the original, ...)
        wanted = [(number, number, record, attribute) for number, record, attribute in self._tagged]
        translations = [
            additive.Translation(record.name, attribute) for *_, record, attribute in wanted
        ]
        for number, command in self._commands:
            for written in command.names:
                name = self._resolve(written, command.scope)
                # An explicit name, or a doc comment, belongs to one declaration only.
                attribute = command.attribute
                if len(command.names) > 1:
                    attribute = replace(attribute, target="", doc="")
                translations.append(additive.Translation(name, attribute))
                if name in self._by_name:
                    home, original = self._by_name[name]
                    wanted.append((number, home, original, attribute))
        namer = additive.Namer(translations)
        made: list[list[Record]] = [[] for _ in self._files]
        named: set[str] = set()
        for number, home, original, attribute in wanted:
            target = namer.name(original.name)
            if attribute.hint or not target or target == original.name:
                continue
            if target in self._by_name or target in named:
                continue
            if additive.used_elsewhere(self._used, original.name, target, number):
                named.add(target)
                made[home].append(_additive(original, target, attribute, namer))
        self.added = len(named)
        result: list[Record] = []
        for file, extra in zip(self._files, made, strict=True):
            result += file
            result += sorted(extra, key=lambda record: (record.line, record.name))
        return result


def _additive(
    original: Record, target: str, attribute: additive.Attribute, namer: additive.Namer
) -> Record:
    doc = attribute.doc or additive.translate_doc(original.doc)
    statement = additive.translate_statement(original.statement, original.name, target, namer)
    return replace(
        original,
        name=clean(target, 1000),
        doc=clean(doc, MAX_DOC_CHARS),
        statement=clean(statement, MAX_STATEMENT_CHARS),
    )
