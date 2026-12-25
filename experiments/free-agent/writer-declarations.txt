"""Find existing Lean declarations by meaning, name or type, in Mathlib, Physlib and PhyslibFrontier.

The agent's `find_declaration` tool runs this in the sandbox (sandbox.py), in the project folder:

    python3 -I declarations.py QUERY

It is a text search (SQLite's FTS5) over each declaration's name, docstring and statement: no model, no
network, nothing from outside Python's standard library. It only reads the Lean files as text; it never runs
them. The index is made at the first search for a version of the dependencies, and kept beside them in
.lake/packages, so it is deleted with them. PhyslibFrontier's own files are read again when they change, so a
search sees what the agent has just written.

The ranking is the one measured in https://github.com/Sudo-RR/PhysRAG/tree/experiment/free-agent
(experiments/free-agent): small models with it used fewer tokens than with grep alone, and found more.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

PACKAGES = Path(".lake/packages")
OURS = Path("PhyslibFrontier")
# Not PhyslibAlpha, in Physlib's package: PhyslibFrontier may not import it.
LIBRARIES = (PACKAGES / "mathlib" / "Mathlib", PACKAGES / "Physlib" / "Physlib", OURS)
INDEX = PACKAGES / ".declarations-1.sqlite"     # a new number when what it holds changes
SHOWN, STATEMENT = 10, 300                      # declarations a search shows, and characters of each statement
LONGEST = 1500                                  # characters of a docstring or statement that are indexed

# ------------------------------------------------------------ reading declarations out of a Lean file

HEADER = re.compile(
    r"\s*(?:@\[[^\]]*\]\s*)*(?:(?:private|protected|noncomputable|partial|unsafe|nonrec|scoped|local)\s+)*"
    r"(?P<kind>class inductive|class abbrev|theorem|lemma|def|abbrev|instance|structure|class|inductive|axiom|opaque)\b"
    r"(?:[ \t]+(?P<name>[^\s:({\[⦃]+))?")
NAME_NEXT = re.compile(r"[ \t]+(?P<name>[^\s:({\[⦃]+)")
NAMESPACE = re.compile(r"namespace\s+(\S+)")
OPENS_SCOPE = re.compile(r"(?:noncomputable\s+)?section\b|mutual\b")
END = re.compile(r"end\b")
ATTRIBUTES_ONLY = re.compile(r"\s*(?:@\[[^\]]*\]\s*)+")
COMMENT_TOKEN = re.compile(r"/-|-/|--")
DOC = re.compile(r"/--(.*?)-/", re.DOTALL)
STATEMENT_END = re.compile(r":=|\bwhere\b|\n[ \t]*\||\n[ \t]*\n")

TO_ADDITIVE = re.compile(r"\bto_additive\b\??(?:\s+\([^)]*\))*(?:\s+(?P<hint>existing|self|none)\b)?"
                         r"(?:\s+(?P<name>[^\W\d][\w.'!?]*))?")


def clean(text: str, limit: int = LONGEST) -> str:
    """Safe to show: anything unprintable (escape sequences, bidirectional controls) and line breaks become spaces."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]


def scan_comments(line: str, depth: int) -> tuple[int, bool]:
    """How deep in block comments (they nest) the line ends, and whether a docstring opened on it."""
    opened = False
    for token in COMMENT_TOKEN.finditer(line):
        if token[0] == "--" and depth == 0:
            break
        if token[0] == "/-":
            opened = opened or (depth == 0 and line[token.end():token.end() + 1] == "-")
            depth += 1
        elif token[0] == "-/" and depth:
            depth -= 1
    return depth, opened


def declarations(text: str) -> list[tuple[int, str, str, str, str | None]]:
    """(line, full name, docstring, statement, additive name) of each named declaration, as a reader would find
    them: names made by macros aren't seen. The last is what its `to_additive` attribute says: a name, "" to work it
    out (additive_names), or None without one."""
    lines = text.split("\n")
    found: list[tuple[int, int, str]] = []      # where its text starts, its header's line, its name
    scopes: list[str | None] = []
    depth, doc = 0, None
    for index, line in enumerate(lines):
        if depth == 0:
            stripped = line.strip()
            if header := HEADER.match(line):
                name = header["name"] or ""
                if not name and header["kind"] != "instance" and index + 1 < len(lines):
                    following = NAME_NEXT.match(lines[index + 1])      # a long name may start the next line
                    name = following["name"] if following else ""
                name = name.rstrip(".")
                if name.startswith("_root_."):
                    name = name.removeprefix("_root_.")
                elif name:
                    name = ".".join([*filter(None, scopes), name])
                found.append((index if doc is None else doc, index, clean(name)))
                doc = None
            elif namespace := NAMESPACE.match(stripped):
                scopes.append(namespace[1])
                doc = None
            elif OPENS_SCOPE.match(stripped):
                scopes.append(None)
                doc = None
            elif END.match(stripped):
                if scopes:
                    scopes.pop()
                doc = None
            elif stripped and not ATTRIBUTES_ONLY.fullmatch(line) and not stripped.startswith("/-"):
                doc = None
        if "/-" in line or "-/" in line:
            depth, opened = scan_comments(line, depth)
            if opened:
                doc = index
    result = []
    for (start, header_line, name), end in zip(found, [f[0] for f in found[1:]] + [len(lines)]):
        if name:
            docstring = DOC.search("\n".join(lines[start:header_line]))
            body = STATEMENT_END.split("\n".join(lines[header_line:end]), maxsplit=1)[0]
            above = header_line     # its attributes: after the last blank line and the docstring
            while above and header_line - above < 20 and lines[above - 1].strip():
                above -= 1
            attributes = DOC.sub("", "\n".join(lines[above:header_line] + [body.split("]")[0]])).rsplit("-/", 1)[-1]
            made = TO_ADDITIVE.search(attributes)
            additive = None if not made or made["hint"] else (made["name"] or "")
            result.append((header_line + 1, name, clean(docstring[1]) if docstring else "", clean(body), additive))
    return result


# ------------------------------------------------------------ the words of a name, a statement or a query

CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
SEPARATORS = re.compile(r"[\W_]+")
# Operators, as Mathlib's names spell them.
SPELLED = ("≤ le < lt ≥ le > lt = eq ≠ ne ↔ iff ∈ mem ∉ notmem ∑ sum ∏ prod ∫⁻ lintegral ∫ integral • smul * mul "
           "+ add / div ⁻¹ inv ^ pow ‖ norm ∃ exists ⨆ iSup ⨅ iInf ⊆ subset ∪ union ∩ inter ∘ comp ⨯ curl √ sqrt "
           "⊤ top ⊥ bot →L clm ≃ₗ linearequiv →ₗ linearmap ⁅ lie").split()
OPERATORS = dict(zip(SPELLED[::2], SPELLED[1::2]))
OPERATOR = re.compile("|".join(map(re.escape, sorted(OPERATORS, key=len, reverse=True))))
STOP = set("a an the of in on for to is are at by with and or that this it its as be if then from when which every "
           "each any all has have we over between into".split())


def words(text: str) -> str:
    """Lower-case words: camel case, underscores and punctuation split."""
    return " ".join(SEPARATORS.split(CAMEL.sub(" ", text))).casefold().strip()


def spelled(text: str) -> str:
    return words(OPERATOR.sub(lambda m: f" {OPERATORS[m[0]]} ", text))


# ------------------------------------------------------------ the names Mathlib's `to_additive` makes

# Most of what its name dictionary says, by lower-case word.
ADDITIVE = dict(zip(*[iter((
    "one zero mul add smul vadd inv neg div sub prod sum finprod finsum tprod tsum pow nsmul npow nsmul zpow zsmul "
    "monoid addMonoid submonoid addSubmonoid group addGroup subgroup addSubgroup semigroup addSemigroup "
    "comm addComm commute addCommute unit addUnit units addUnits magma addMagma haar addHaar "
    "torsor addTorsor cyclic addCyclic conj addConj "
    "multipliable summable multiplicative additive").split())] * 2))
# And its exceptions: what those words give, and what it is called instead.
RENAMED = [(re.compile(old), new) for old, new in (
    (r"(?<![A-Za-z])add(Single|Support|Indicator)", lambda m: m[1].lower()), (r"Add(Single|Support|Indicator)", r"\1"),
    (r"([aA])ddComm(?:Add)?(?=[A-Z])", r"\1ddComm"), (r"(?<![A-Za-z])addComm(?![A-Za-z])", "comm"),
    (r"(?<![A-Za-z])zero_le(?![A-Za-z])", "nonneg"), (r"(?<![A-Za-z])zero_lt(?![A-Za-z])", "pos"),
    (r"(?<![A-Za-z])le_zero(?![A-Za-z])", "nonpos"), (r"(?<![A-Za-z])lt_zero(?![A-Za-z])", "neg"))]
NAME_WORD = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])|[^A-Za-z0-9]+")


def additive_part(part: str) -> str:
    """One part of a name, turned additive: `mul_comm` is `add_comm`, and `CommMonoid` is `AddCommMonoid`."""
    def turn(word: str) -> str:
        new = ADDITIVE.get(word.casefold(), word)
        return new[0].upper() + new[1:] if word[0].isupper() else new

    part = "".join(map(turn, NAME_WORD.findall(part)))
    for old, new in RENAMED:
        part = old.sub(new, part)
    return part


def additive_names(name: str, given: str) -> list[str]:
    """What `to_additive` may call the additive version of `name`, likeliest first. `given` is the name written in
    the attribute, if any."""
    *space, last = name.split(".")
    if given:
        last = given.split(".")[-1]
        spaces = [given.split(".")[:-1]] if "." in given else []
    else:
        last, spaces = additive_part(last), []
    return [".".join([*parts, last]) for parts in [*spaces, [additive_part(part) for part in space], space]]


ADDITIVE_DOC = {"product": "sum", "products": "sums", "multiplication": "addition", "multiplicative": "additive",
                "inverse": "negation", "one": "zero"}


# ------------------------------------------------------------ the index

def entry(path: str, line: int, name: str, doc: str, statement: str) -> tuple[str, str, str, str]:
    """What the index holds for a declaration: its name, its docstring, its statement's words, and what is shown."""
    return name, doc, spelled(statement), f"{name} : {statement[:STATEMENT]}\n  {path}:{line}"


def additive_entries(files: list[tuple[str, str, list]]) -> dict[str, list]:
    """By file, the declarations `to_additive` makes in Mathlib and Physlib: each under the likeliest name that
    some file uses, if no file declares it."""
    declared = {name for *_, found in files for _, name, *_ in found}
    used = {word for _, text, _ in files for word in re.findall(r"[^\W\d][\w.'!?]*", text)}

    def in_use(name: str) -> bool:      # in full, or as a file that opens a namespace writes it
        parts = name.split(".")
        return any(".".join(parts[n:]) in used for n in range(len(parts)))

    entries: dict[str, list] = {}
    for path, _, found in files:
        for line, name, doc, statement, given in found:
            names = [] if given is None else [new for new in additive_names(name, given) if new != name]
            made = next(filter(used.__contains__, names), None) or next(filter(in_use, names), None)
            if made and declared.isdisjoint(names):
                declared.add(made)
                doc = " ".join(ADDITIVE_DOC.get(word.casefold(), word) for word in doc.split())
                indexed = " ".join(ADDITIVE.get(word, word).casefold() for word in spelled(statement).split())
                shown = f"{made} : made by `to_additive` from {name} : {statement[:STATEMENT]}\n  {path}:{line}"
                entries.setdefault(path, []).append((made, doc, indexed, shown))
    return entries


def lean_files(folder: Path) -> list[tuple[str, bytes]]:
    return [(path.as_posix(), path.read_bytes()) for path in sorted(folder.rglob("*.lean")) if path.is_file()]


def add(db: sqlite3.Connection, path: str, data: bytes, entries: list, uses) -> None:
    """Put a file's declarations in the index. `uses(word)`: how many statements use a name."""
    first = db.execute("select coalesce(max(last), 0) + 1 from files").fetchone()[0]
    for rowid, (name, doc, statement, shown) in enumerate(entries, first):
        db.execute("insert into found(rowid, name, doc, statement, shown, uses) values (?, ?, ?, ?, ?, ?)",
                   (rowid, words(name), doc, statement, shown, uses(name) + uses(name.split(".")[-1])))
    db.execute("insert into files values (?, ?, ?, ?)",
               (path, hashlib.sha256(data).hexdigest(), first, first + len(entries) - 1))


def build(index: Path) -> None:
    """Read all three libraries: about a minute. Written beside the index and moved there once whole."""
    hashed = {path: data for folder in LIBRARIES for path, data in lean_files(folder)}
    files = [(path, text, declarations(text)) for path, data in hashed.items()
             for text in [data.decode(errors="replace")]]
    uses = Counter(word for *_, found in files for _, _, _, statement, _ in found
                   for word in set(re.findall(r"[\w.']+", statement)))
    additive = additive_entries(files)
    part = index.with_name(f"{index.name}.{os.urandom(4).hex()}")
    try:
        db = sqlite3.connect(part)
        db.executescript("""
            create table files(path text primary key, hash text, first integer, last integer);
            create table uses(word text primary key, n integer) without rowid;
            create virtual table found using fts5(name, doc, statement, shown unindexed, uses unindexed,
                                                  tokenize='porter unicode61');""")
        db.executemany("insert into uses values (?, ?)", uses.items())
        for path, _, found in files:
            entries = [entry(path, *declaration[:4]) for declaration in found]
            add(db, path, hashed[path], entries + additive.get(path, []), uses.__getitem__)
        db.commit()
        db.close()
        part.replace(index)
    finally:
        part.unlink(missing_ok=True)


def refresh(db: sqlite3.Connection) -> None:
    """Read again the project's own files that changed since the last search."""
    known = {path: rest for path, *rest in
             db.execute("select path, hash, first, last from files where path like ?", (f"{OURS}/%",))}
    now = dict(lean_files(OURS))
    stale = [path for path, (seen, *_) in known.items()
             if path not in now or hashlib.sha256(now[path]).hexdigest() != seen]
    for path in stale:
        db.execute("delete from found where rowid between ? and ?", known[path][1:])
        db.execute("delete from files where path = ?", (path,))

    def uses(word: str) -> int:     # as counted when the index was made: close enough for a few new files
        return (db.execute("select n from uses where word = ?", (word,)).fetchone() or (0,))[0]

    for path, data in now.items():
        if path not in known or path in stale:
            entries = [entry(path, *declaration[:4]) for declaration in declarations(data.decode(errors="replace"))]
            add(db, path, data, entries, uses)


def search(query: str) -> str:
    """The best matches, each as its name, its statement and where it is."""
    terms = [term for term in dict.fromkeys(spelled(query).split()) if term not in STOP][:40]
    if not terms:
        return "No matches: describe the declaration in a few words, or give its name or type."
    if not INDEX.exists():
        build(INDEX)
    db = sqlite3.connect(INDEX, timeout=300, isolation_level=None)
    db.execute("begin immediate")       # another writer of yours may share these dependencies
    refresh(db)
    hits = db.execute("select shown, bm25(found, 3, 2, 1) as score, uses from found where found match ? "
                      "order by score limit 400", (" OR ".join(f'"{term}"' for term in terms),)).fetchall()
    named = []
    if len(query.split()) == 1:     # a name, or the end of one: what is called exactly that comes first
        named = [hit for hit in db.execute("select shown, 0, uses from found where found match ?",
                                           (f'name : "{words(query)}"',))
                 if f".{hit[0].split(' : ')[0]}".endswith(f".{query.strip().removeprefix('_root_.')}")]
    db.execute("commit")
    for some in (named, hits):
        some.sort(key=lambda hit: hit[1] - 0.5 * math.log1p(hit[2]))    # a name that is used a lot is likelier
    return "\n".join(list(dict.fromkeys(shown for shown, *_ in named + hits))[:SHOWN]) or "No matches."


if __name__ == "__main__":
    asked = " ".join(sys.argv[1:])
    try:
        print(search(asked))
    except sqlite3.DatabaseError:       # a damaged index would fail every search: make it again, once
        INDEX.unlink(missing_ok=True)
        print(search(asked))
