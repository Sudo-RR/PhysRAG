"""Which existing declarations each Frontier declaration's source refers to, and a sample of them.

Usage: python targets.py WORK_DIR FRONTIER_CHECKOUT

Lexical, so it under-counts: a name is resolved only if it is written in full, or relative to an
enclosing or opened namespace. Dot notation on a term (`h.trans`) is not resolved.
"""

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from common import load, order, save, say

LIBRARIES = ("mathlib", "physlib", "frontier")
PER_LIBRARY = 14
MAX_USERS = 25
"""A name more Frontier declarations use than this is vocabulary, not something to look up."""
TOKEN = re.compile(r"[^\W\d][\w'!?₀-₉]*(?:\.[^\W\d][\w'!?₀-₉]*)*")
COMMENT = re.compile(r"/-.*?-/|--[^\n]*", re.DOTALL)
OPEN = re.compile(r"^\s*open (?:scoped )?([^\n(]+)", re.MULTILINE)

work, frontier = map(Path, sys.argv[1:3])
records = {name: load(work / f"records-{name}.json") for name in LIBRARIES}
library = {}
for name in LIBRARIES:
    for path, line, kind, declared, _, doc, statement, _ in records[name]:
        library.setdefault(declared, (name, path, line, kind, doc, statement))

by_path = defaultdict(list)
for row in records["frontier"]:
    by_path[row[0]].append((row[1], row[3]))
uses = {}
for path, declared in by_path.items():
    source = (frontier / path).read_text("utf8")
    code = COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), source)
    lines = code.split("\n")
    opened = sorted({scope for m in OPEN.finditer(code) for scope in m[1].split()})
    declared.sort()
    ends = [line for line, _ in declared[1:]] + [len(lines) + 1]
    for (line, name), end in zip(declared, ends, strict=True):
        parts = name.split(".")
        scopes = [".".join(parts[:n]) for n in range(len(parts) - 1, 0, -1)] + opened
        found = set()
        for token in set(TOKEN.findall("\n".join(lines[line - 1 : end - 1]))):
            if len(token) < 5:
                continue
            for full in [f"{scope}.{token}" for scope in scopes] + [token]:
                if full in library and full != name:
                    found.add(full)
                    break
        uses[name] = sorted(found)

users = Counter(name for found in uses.values() for name in found)
sample = []
for lib in LIBRARIES:
    pool = [n for n, count in users.items() if library[n][0] == lib and count <= MAX_USERS]
    pool.sort(key=lambda n: order("frontier-search-v1", n))
    say(lib, "used", sum(library[n][0] == lib for n in users), "eligible", len(pool))
    sample += pool[:PER_LIBRARY]
save(work / "targets.json", {"uses": uses, "sample": sample})
for name in sample:
    lib, path, line, kind, doc, statement = library[name]
    say(f"[{lib}] {kind} {name} {path}:{line} | {doc[:100]} | {statement[:120]}")
