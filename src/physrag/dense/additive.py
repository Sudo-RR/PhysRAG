"""The declarations that Mathlib's ``to_additive`` attribute makes, named from source text.

Elaborating ``@[to_additive] theorem mul_comm ...`` also declares ``add_comm``. No source
file declares ``add_comm``, so a reader that does not elaborate never sees it. This module
follows the attribute's rules, from Mathlib's ``Mathlib/Tactic/Translate``, on text alone:

1. **Find** each ``to_additive`` attribute outside comments and strings: in an ``@[...]``
   list attached to a declaration, in an ``attribute [...] name ...`` command, or as an
   ``insert_to_additive_translation`` command.
2. **Read** its arguments: ``existing``, ``self`` or ``none``; options in parentheses; an
   explicit name; a doc comment.
3. **Name** the additive declaration as ``targetName`` does: ``guessName`` on the last
   name component, and the namespace translated through the translations the source
   itself declares, so ``MonoidHom.map_mul`` gives ``AddMonoidHom.map_add``.

The dictionaries are Mathlib's at commit e97ceade1435 (5 December 2026). Reading is linear
in the length of the text, whatever the text holds.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, cast

from physrag.benchmark.baseline_a import Declaration

type Hint = Literal["", "existing", "self", "none"]

NAME_DICT: Final[Mapping[str, tuple[str, ...]]] = {
    "one": ("Zero",),
    "mul": ("Add",),
    "smul": ("VAdd",),
    "inv": ("Neg",),
    "div": ("Sub",),
    "sdiv": ("VSub",),
    "prod": ("Sum",),
    "hmul": ("HAdd",),
    "hsmul": ("HVAdd",),
    "hdiv": ("HSub",),
    "hpow": ("HSMul",),
    "finprod": ("Finsum",),
    "tprod": ("TSum",),
    "pow": ("NSMul",),
    "npow": ("NSMul",),
    "zpow": ("ZSMul",),
    "mabs": ("Abs",),
    "monoid": ("Add", "Monoid"),
    "submonoid": ("Add", "Submonoid"),
    "group": ("Add", "Group"),
    "subgroup": ("Add", "Subgroup"),
    "semigroup": ("Add", "Semigroup"),
    "torsor": ("Add", "Torsor"),
    "magma": ("Add", "Magma"),
    "haar": ("Add", "Haar"),
    "prehaar": ("Add", "Prehaar"),
    "unit": ("Add", "Unit"),
    "units": ("Add", "Units"),
    "cyclic": ("Add", "Cyclic"),
    "semigrp": ("Add", "Semigrp"),
    "grp": ("Add", "Grp"),
    "commute": ("Add", "Commute"),
    "semiconj": ("Add", "Semiconj"),
    "conjugates": ("Add", "Conjugates"),
    "conj": ("Add", "Conj"),
    "commutator": ("Add", "Commutator"),
    "rootable": ("Divisible",),
    "zpowers": ("ZMultiples",),
    "powers": ("Multiples",),
    "multipliable": ("Summable",),
    "gpfree": ("APFree",),
    "quantale": ("Add", "Quantale"),
    "square": ("Even",),
    "mconv": ("Conv",),
    "irreducible": ("Add", "Irreducible"),
    "mlconvolution": ("LConvolution",),
}
"""Mathlib's ``ToAdditive.nameDict``: one name part to its additive parts."""

ABBREVIATION_DICT: Final[Mapping[str, str]] = {
    "isCancelAdd": "IsCancelAdd",
    "isLeftCancelAdd": "IsLeftCancelAdd",
    "isRightCancelAdd": "IsRightCancelAdd",
    "cancelAdd": "AddCancel",
    "leftCancelAdd": "AddLeftCancel",
    "rightCancelAdd": "AddRightCancel",
    "cancelCommAdd": "AddCancelComm",
    "commAdd": "AddComm",
    "zero_le": "Nonneg",
    "zeroLE": "Nonneg",
    "zero_lt": "Pos",
    "zeroLT": "Pos",
    "lezero": "Nonpos",
    "le_zero": "Nonpos",
    "ltzero": "Neg",
    "lt_zero": "Neg",
    "addAntidiagonal": "Antidiagonal",
    "addSingle": "Single",
    "addSupport": "Support",
    "addTSupport": "TSupport",
    "addPointed": "Pointed",
    "addSpanning": "Spanning",
    "addIndicator": "Indicator",
    "isEven": "Even",
    "isRegular": "IsAddRegular",
    "isLeftRegular": "IsAddLeftRegular",
    "isRightRegular": "IsAddRightRegular",
    "hasUniqueRoots": "HasUniqueDiv",
    "hasFundamentalDomain": "HasAddFundamentalDomain",
    "quotientMeasure": "AddQuotientMeasure",
    "negFun": "InvFun",
    "uniqueProds": "UniqueSums",
    "orderOf": "AddOrderOf",
    "zeroLePart": "PosPart",
    "leZeroPart": "NegPart",
    "isScalarTower": "VAddAssocClass",
    "isOfFinOrder": "IsOfFinAddOrder",
    "isCentralScalar": "IsCentralVAdd",
    "function_addSemiconj": "Function_semiconj",
    "function_addCommute": "Function_commute",
    "divisionAddMonoid": "SubtractionMonoid",
    "subNegAddMonoid": "SubNegMonoid",
    "subNegZeroAddMonoid": "SubNegZeroMonoid",
    "modularCharacter": "AddModularCharacter",
    "addShift": "Shift",
    "addSubshift": "Subshift",
    "isQuotientCoveringMap": "IsAddQuotientCoveringMap",
    "addExact": "Exact",
    "isMonHom": "IsAddMonHom",
    "isPGroup": "IsAddPGroup",
    "mapMon": "MapAddMon",
    "monObj": "AddMonObj",
    "isModHom": "IsAddModHom",
    "mapMod": "MapAddMod",
    "modObj": "AddModObj",
    "yonedaMon": "YonedaAddMon",
    "conGen": "AddConGen",
    "unoneD": "unzeroD",
    "unone": "unzero",
}
"""Mathlib's ``ToAdditive.abbreviationDict``: fixes applied after ``NAME_DICT``."""

END_CAPITAL_NAMES: Final[Mapping[str, tuple[str, ...]]] = {
    "LE": ("",),
    "LT": ("",),
    "GE": ("",),
    "GT": ("",),
    "WF": ("",),
    "Coe": ("TC", "T", "HTCT"),
}
"""Mathlib's ``GuessName.endCapitalNames``: names that end in capitals."""

MAX_USED_NAMES: Final = 4_000_000
"""Entries kept in a source's table of used names. Mathlib needs about 550,000; past the
limit, names are no longer recorded and the declarations that need them are not kept."""

MAX_RUN_PARTS: Final = 6
"""The longest run of a name's dotted parts that counts as a use."""

_LEXEME: Final = re.compile(r"/-|--|\"|'")
_BLOCK: Final = re.compile(r"/-|-/")
_STRING: Final = re.compile(r'"(?:\\.|[^"\\])*"')
_CHAR: Final = re.compile(r"'(?:\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|.)|[^\\'\n])'")
_IDENT_CHAR: Final = re.compile(r"[\w'!?.]")
_NOT_NEWLINE: Final = re.compile(r"[^\n]")
_NEWLINE: Final = re.compile(r"\n")
_BRACKETS: Final = re.compile(r"[\[\]()]")
_LIST_START: Final = re.compile(r"@\[")
_COMMAND_START: Final = re.compile(r"(?m)^[ \t]*(?:(?:local|scoped)[ \t]+)?attribute[ \t]*\[")
_INSERT: Final = re.compile(
    r"(?m)^[ \t]*insert_to_additive_translation[ \t]+([^\s]+)[ \t]+([^\s]+)[ \t]*$"
)
_TO_ADDITIVE: Final = re.compile(r"\s*to_additive\??(?![\w'!?.])")
_HINT: Final = re.compile(r"\s*(existing|self|none)(?![\w'!?.])")
_SPACE: Final = re.compile(r"\s*")
_PART: Final = r"(?:«[^»\n]*»|[^\W\d][\w'!?]*)"
NAME: Final = re.compile(rf"{_PART}(?:\.{_PART})*")
"""A Lean name: identifiers, possibly in guillemets, joined by dots."""
_NAMES_LINE: Final = re.compile(r"[ \t]+[^\s].*")
_NAMESPACE: Final = re.compile(r"namespace\s+(\S+)")
_OPENS_SCOPE: Final = re.compile(r"(?:noncomputable\s+)?section\b|mutual\b")
_END: Final = re.compile(r"end\b")


def _is_upper(char: str) -> bool:
    """Lean's ``Char.isUpper``: ASCII capitals only."""
    return "A" <= char <= "Z"


def _lower(text: str) -> str:
    """Lean's ``String.toLower``: ASCII capitals only."""
    return "".join(chr(ord(char) + 32) if _is_upper(char) else char for char in text)


def split_case(text: str) -> list[str]:
    """Mathlib's ``String.splitCase``: ``InvHMulLE_ne`` gives ``Inv, HMul, LE, _, ne``."""
    parts: list[str] = []
    rest = text
    while True:
        cut = None
        for index in range(len(rest) - 1):
            here, after = rest[index], rest[index + 1]
            if here == "_" or after == "_":
                cut = index + 1
                break
            if _is_upper(after):
                endings = END_CAPITAL_NAMES.get(rest[: index + 1], ())
                ending = next((end for end in endings if rest.startswith(end, index + 1)), None)
                if ending is not None:
                    cut = index + 1 + len(ending)
                    break
                if not _is_upper(here):
                    cut = index + 1
                    break
        if cut is None:
            parts.append(rest)
            return parts
        parts.append(rest[:cut])
        rest = rest[cut:]


def _decapitalize_seq(text: str) -> str:
    """Lower-case the leading run of capitals."""
    index = 0
    while index < len(text) and _is_upper(text[index]):
        index += 1
    return _lower(text[:index]) + text[index:]


def _decapitalize_like(model: str, text: str) -> str:
    return text if not model or _is_upper(model[0]) else _decapitalize_seq(text)


def _apply_name_dict(parts: Sequence[str]) -> list[str]:
    result: list[str] = []
    for part in parts:
        found = NAME_DICT.get(_lower(part))
        if found is None:
            result.append(part)
        else:
            result.append(_decapitalize_like(part, found[0]))
            result.extend(found[1:])
    return result


def _fix_abbreviation(parts: Sequence[str]) -> str:
    """Mathlib's ``fixAbbreviation``: its two lists are ``todo`` and ``held``."""
    out: list[str] = []
    todo = list(parts)
    held: list[str] = []
    while todo or held:
        if not todo:
            out.append(held[0])
            todo, held = held[1:], []
            continue
        first = todo.pop(0)
        held.append(first)
        joined = "".join(held)
        if first == "_" and _is_upper(joined[0]):
            out.append(held[0])
            todo, held = held[1:] + todo, []
            continue
        post = ABBREVIATION_DICT.get(_decapitalize_seq(joined))
        if post is not None:
            out.append(_decapitalize_like(joined, post))
            held = []
    return "".join(out)


def guess_name(component: str) -> str:
    """Mathlib's ``guessName`` for one name component: ``mul_comm`` gives ``add_comm``."""
    return "'".join(
        _fix_abbreviation(_apply_name_dict(split_case(token))) for token in component.split("'")
    )


def mask(text: str) -> str:
    """``text`` with comments, strings and character literals blanked and newlines kept,
    so every offset and line stays where it was."""
    pieces: list[str] = []
    done = position = 0
    while match := _LEXEME.search(text, position):
        start, lexeme = match.start(), match.group()
        if lexeme == "--":
            newline = text.find("\n", start)
            end = len(text) if newline < 0 else newline
        elif lexeme == "/-":
            depth, end = 0, len(text)
            for token in _BLOCK.finditer(text, start):
                depth += 1 if token.group() == "/-" else -1
                if depth == 0:
                    end = token.end()
                    break
        elif lexeme == '"':
            string = _STRING.match(text, start)
            end = string.end() if string else len(text)
        else:
            follows_name = start > 0 and _IDENT_CHAR.match(text, start - 1) is not None
            char = None if follows_name else _CHAR.match(text, start)
            if char is None:
                position = start + 1
                continue
            end = char.end()
        pieces += [text[done:start], _NOT_NEWLINE.sub(" ", text[start:end])]
        done = position = end
    pieces.append(text[done:])
    return "".join(pieces)


def _pairs(masked: str) -> dict[int, int]:
    """Each bracket or parenthesis that is closed, mapped to where it closes."""
    pairs: dict[int, int] = {}
    stacks: dict[str, list[int]] = {"[": [], "(": []}
    for bracket in _BRACKETS.finditer(masked):
        char, index = bracket.group(), bracket.start()
        if char in stacks:
            stacks[char].append(index)
        else:
            stack = stacks["[" if char == "]" else "("]
            if stack:
                pairs[stack.pop()] = index
    return pairs


def _entries(masked: str, start: int, end: int, pairs: Mapping[int, int]) -> Iterator[int]:
    """Where each comma-separated entry of an attribute list starts."""
    index = start
    yield index
    while index < end:
        if index in pairs:
            index = pairs[index] + 1
            continue
        if masked[index] == ",":
            yield index + 1
        index += 1


@dataclass(frozen=True, slots=True)
class Attribute:
    """One ``to_additive`` attribute, as written."""

    end: int
    """Offset of the ``]`` that closes its list."""
    hint: Hint
    target: str
    """The explicit name, or empty."""
    doc: str
    """The explicit doc comment's text, or empty."""


def _parse(text: str, masked: str, start: int, end: int, pairs: Mapping[int, int]) -> Attribute:
    """The arguments of the ``to_additive`` attribute at ``start``, in a list closed at
    ``end``. Whatever cannot be read is left out."""
    position = start
    hint: Hint = ""
    if found := _HINT.match(masked, position, end):
        hint = cast("Hint", found[1])
        position = found.end()
    while True:
        position = _SPACE.match(text, position, end).end()  # type: ignore[union-attr]
        if masked.startswith("(", position) and pairs.get(position, end) < end:
            position = pairs[position] + 1
        else:
            break
    target = ""
    if name := NAME.match(text, position, end):
        target = name.group()
        position = _SPACE.match(text, name.end(), end).end()  # type: ignore[union-attr]
    doc = ""
    # The list closes after the comment does, since comments are masked.
    if text.startswith("/--", position) and (close := text.find("-/", position + 3, end)) >= 0:
        doc = text[position + 3 : close]
    return Attribute(end, hint, target, doc)


def _lists(
    text: str, masked: str, pairs: Mapping[int, int], start: re.Pattern[str]
) -> Iterator[tuple[int, Attribute]]:
    """Each attribute list that ``start`` opens and that holds ``to_additive``, with the
    offset of the list's ``[``."""
    for opening in start.finditer(masked):
        bracket = opening.end() - 1
        close = pairs.get(bracket)
        if close is None:
            continue
        for entry in _entries(masked, bracket + 1, close, pairs):
            head = _TO_ADDITIVE.match(masked, entry, close)
            if head is not None:
                yield bracket, _parse(text, masked, head.end(), close, pairs)
                break


def scopes(masked: str) -> list[tuple[str, ...]]:
    """The namespaces open at the start of each line, tracked as baseline A tracks them."""
    stack: list[str | None] = []
    result: list[tuple[str, ...]] = []
    for line in masked.split("\n"):
        result.append(tuple(part for part in stack if part))
        stripped = line.strip()
        if found := _NAMESPACE.match(stripped):
            stack.append(found[1])
        elif _OPENS_SCOPE.match(stripped):
            stack.append(None)
        elif _END.match(stripped) and stack:
            stack.pop()
    return result


@dataclass(frozen=True, slots=True)
class Tagged:
    """A declaration of the file with a ``to_additive`` attribute in its ``@[...]`` list."""

    declaration: Declaration
    attribute: Attribute


@dataclass(frozen=True, slots=True)
class Command:
    """A ``to_additive`` attribute given to names by a command, as the names are written,
    with the namespaces open where the command is."""

    names: tuple[str, ...]
    scope: tuple[str, ...]
    attribute: Attribute


@dataclass(frozen=True, slots=True)
class FileAttributes:
    tagged: tuple[Tagged, ...]
    commands: tuple[Command, ...]


class _Ends:
    """Where the attribute lists after an offset end: the first character after it that is
    neither blank nor in an ``@[...]`` list. Each list is crossed once, however many
    attributes ask."""

    def __init__(self, masked: str, pairs: Mapping[int, int]) -> None:
        self._masked = masked
        self._pairs = pairs
        self._known: dict[int, int] = {}

    def __call__(self, position: int) -> int:
        crossed: list[int] = []
        while True:
            position = _SPACE.match(self._masked, position).end()  # type: ignore[union-attr]
            if position in self._known:
                position = self._known[position]
                break
            close = self._pairs.get(position + 1)
            if close is None or not self._masked.startswith("@[", position):
                break
            crossed.append(position)
            position = close + 1
        for start in crossed:
            self._known[start] = position
        return position


def file_attributes(text: str, found: Sequence[Declaration]) -> FileAttributes:
    """The ``to_additive`` attributes of a file whose declarations are ``found``."""
    if "to_additive" not in text:
        return FileAttributes((), ())
    masked = mask(text)
    pairs = _pairs(masked)
    starts = [0, *(match.end() for match in _NEWLINE.finditer(masked))]
    headers = [declaration.line - 1 for declaration in found]
    ends = _Ends(masked, pairs)
    tagged: list[Tagged] = []
    for _, attribute in _lists(text, masked, pairs, _LIST_START):
        # A list belongs to the next declaration if only blank space, comments and other
        # lists come between them; a list on the declaration's own header line counts.
        index = bisect_left(headers, bisect_right(starts, attribute.end) - 1)
        if index == len(found) or not found[index].name:
            continue
        if ends(attribute.end + 1) >= starts[headers[index]]:
            tagged.append(Tagged(found[index], attribute))
    lines = masked.split("\n")
    line_scopes = scopes(masked)
    commands: list[Command] = []
    for bracket, attribute in _lists(text, masked, pairs, _COMMAND_START):
        line = bisect_right(starts, attribute.end) - 1
        names = masked[attribute.end + 1 : starts[line] + len(lines[line])].split()
        following = line + 1
        while following < len(lines) and _NAMES_LINE.fullmatch(lines[following]):
            names += lines[following].split()
            following += 1
        scope = line_scopes[bisect_right(starts, bracket) - 1]
        commands.append(Command(tuple(names), scope, attribute))
    for insert in _INSERT.finditer(masked):
        existing = Attribute(insert.end(), "existing", f"_root_.{insert[2]}", "")
        commands.append(Command((insert[1],), (), existing))
    return FileAttributes(tuple(tagged), tuple(commands))


@dataclass(frozen=True, slots=True)
class Translation:
    """A ``to_additive`` attribute on a declaration known by its full name."""

    source: str
    attribute: Attribute


class Namer:
    """Additive names as ``targetName`` makes them, from the source's own translations.

    A translation's namespace is translated through the translations of its prefixes, so
    those are named first: names with fewer parts come first."""

    def __init__(self, translations: Iterable[Translation]) -> None:
        by_source: dict[str, Attribute] = {}
        for translation in translations:
            by_source.setdefault(translation.source, translation.attribute)
        self._names: dict[str, str | None] = {}
        for source in sorted(by_source, key=lambda name: name.count(".")):
            self._names[source] = self._target(source, by_source[source])

    def name(self, source: str) -> str | None:
        """The additive name of ``source``, if it has a translation with a public name."""
        return self._names.get(source)

    def namespace(self, name: str) -> str:
        """Lean's ``Name.mapPrefix``: ``name``, with its longest prefix that has a
        translation replaced by that translation."""
        parts = name.split(".") if name else []
        for keep in range(len(parts), 0, -1):
            translated = self._names.get(".".join(parts[:keep]))
            if translated is not None:
                return ".".join([translated, *parts[keep:]])
        return name

    def _target(self, source: str, attribute: Attribute) -> str | None:
        if attribute.hint == "none":
            return None
        if attribute.hint == "self":
            return source
        prefix, _, last = source.rpartition(".")
        namespace = self.namespace(prefix)
        target = attribute.target
        if not target:
            return _join(namespace, guess_name(last))
        if target.startswith("_root_."):
            return target.removeprefix("_root_.")
        parts = namespace.split(".") if namespace else []
        return _join(".".join(parts[: max(len(parts) - target.count("."), 0)]), target)


def _join(namespace: str, name: str) -> str:
    return f"{namespace}.{name}" if namespace else name


class UsedNames:
    """The names that appear in a source's files, and whether in more than one file.

    Each name in a file counts with every run of up to ``MAX_RUN_PARTS`` of its dotted
    parts, so ``f.map_add.symm`` counts as ``map_add`` and ``f.map_add`` too."""

    def __init__(self, limit: int = MAX_USED_NAMES) -> None:
        self._first: dict[str, int] = {}
        self._limit = limit

    def add(self, file: int, text: str) -> None:
        first = self._first
        for name in set(NAME.findall(text)):
            parts = name.split(".")
            for low in range(len(parts)):
                for high in range(low + 1, min(low + MAX_RUN_PARTS, len(parts)) + 1):
                    run = ".".join(parts[low:high])
                    seen = first.get(run)
                    if seen is None:
                        if len(first) < self._limit:
                            first[run] = file
                    elif seen != file:
                        first[run] = -1

    def elsewhere(self, name: str, file: int) -> bool:
        """Whether ``name`` appears in a file other than ``file``."""
        seen = self._first.get(name)
        return seen is not None and seen != file


def used_elsewhere(used: UsedNames, source: str, target: str, file: int) -> bool:
    """Whether a file other than ``file`` uses ``target``: its full name or a suffix of two
    or more parts, or, when the namespace is unchanged, its last part alone."""
    parts = target.split(".")
    suffixes = (".".join(parts[start:]) for start in range(len(parts) - 1))
    if any(used.elsewhere(suffix, file) for suffix in suffixes):
        return True
    same_namespace = source.rpartition(".")[0] == target.rpartition(".")[0]
    return same_namespace and used.elsewhere(parts[-1], file)


_DOC_WORDS: Final[Mapping[str, str]] = {
    "product": "sum",
    "products": "sums",
    "multiplicative": "additive",
    "multiplicatively": "additively",
    "multiplication": "addition",
}
_DOC_WORD: Final = re.compile(r"\b(?:" + "|".join(_DOC_WORDS) + r")\b", re.IGNORECASE)
_SYMBOLS: Final = (("∏", "∑"), (" * ", " + "), (" / ", " - "))
_INVERSE: Final = re.compile(r"([\w'.]+|\([^()\n]*\))⁻¹")
_ONE: Final = re.compile(r"(?<![\w.'])(?<![+\-^])(?<![+\-^] )1(?![\w.'])(?! ?[+\-])")
"""A ``1`` that is the multiplicative identity: not an operand of ``+`` or ``-``, nor an
exponent, which in a multiplicative statement are numbers whose type does not change."""


def translate_doc(doc: str) -> str:
    """A multiplicative doc comment in additive words: ``product`` becomes ``sum``."""

    def word(match: re.Match[str]) -> str:
        found = match.group()
        replacement = _DOC_WORDS[found.lower()]
        return replacement[0].upper() + replacement[1:] if found[0].isupper() else replacement

    return _symbols(_DOC_WORD.sub(word, doc))


def translate_statement(statement: str, source: str, target: str, namer: Namer) -> str:
    """A multiplicative statement in additive notation: its own name, the names the source
    translates, ``∏``, ``*``, ``/``, ``⁻¹`` and the identity ``1``. Powers are left as they
    are. It can slip, so a lookup says which
    declaration a statement was translated from."""
    own, new = source.rpartition(".")[2], target.rpartition(".")[2]

    def name(match: re.Match[str]) -> str:
        found = match.group()
        if found == own:
            return new
        return namer.name(found) or found

    text = _ONE.sub("0", NAME.sub(name, statement))
    while True:
        # Each pass removes at least one ⁻¹ from a statement of at most a few thousand
        # characters: a⁻¹⁻¹ becomes (-a)⁻¹, then (-(-a)).
        text, count = _INVERSE.subn(r"(-\1)", text)
        if not count:
            return _symbols(text)


def _symbols(text: str) -> str:
    for multiplicative, additive in _SYMBOLS:
        text = text.replace(multiplicative, additive)
    return text
