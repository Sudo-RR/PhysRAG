"""Whether `exact?` closes real proof steps that the Writer's search has no lemma for.

Usage: python goals.py WRITER_FOLDER PROJECT STATE SHARD SHARDS

PROJECT is a checkout of PhyslibFrontier. All Lean runs in the Writer's Docker sandbox. One JSON
line a goal.
"""

import json
import re
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LIMIT = 600
STEP = re.compile(r"^(\s+)(· )?exact ([^\W\d][\w.'!?]*)((?: .*)?)$")
AWKWARD = re.compile(r"\bby\b|\bfun\b|\?_|<;>|--|;")


def say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def steps(root: Path, known: set[str]) -> list[tuple[str, int, str]]:
    """(file, line from 0, lemma as written) of each one-line `exact lemma ...` step."""
    found = []
    for file in sorted(root.rglob("*.lean")):
        lines = file.read_text("utf8").split("\n")
        for number, line in enumerate(lines):
            if not (match := STEP.match(line)):
                continue
            following = next((x for x in lines[number + 1 :] if x.strip()), "")
            if len(following) - len(following.lstrip()) > len(match[1]) + len(match[2] or ""):
                continue  # the term goes on
            term, name = match[4], match[3]
            if AWKWARD.search(term) or any(term.count(a) != term.count(b) for a, b in ("()", "⟨⟩")):
                continue
            if len(name) >= 4 and name in known:
                found.append((file.relative_to(root.parent).as_posix(), number, name))
    return found


def suffixes(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[n:]) for n in range(len(parts))]


def variant(text: str, number: int, tactic: str, mathlib: bool = False) -> str:
    """The file up to the end of the proof with the step, and `tactic` in the step's place."""
    lines = text.split("\n")
    end = next(
        (
            n
            for n in range(number + 1, len(lines))
            if lines[n].strip() and not lines[n][0].isspace()
        ),
        len(lines),
    )
    lines[number] = STEP.sub(lambda m: f"{m[1]}{m[2] or ''}{tactic}", lines[number])
    lines = lines[:end]
    if mathlib:
        first = next(n for n, line in enumerate(lines) if re.match(r"(public )?import ", line))
        lines[first] = (
            f"{'public ' if 'module' in lines[:first] else ''}import Mathlib\n{lines[first]}"
        )
    return "\n".join(lines) + "\n"


def main(writer: Path, project: Path, state: Path, shard: int, shards: int) -> None:
    sys.path.insert(0, str(writer / "writer"))
    from sandbox import Sandbox

    cfg = tomllib.loads((writer / "writer.toml").read_text("utf8"))
    reviewer = tomllib.loads((writer.parent / "Reviewer/reviewer.toml").read_text("utf8"))
    sandbox = Sandbox(cfg, reviewer["dependencies"], project, state)
    sandbox.prepare_dependencies()
    sandbox.find_declaration("make the index")
    listed = sandbox.run(
        "python3 -c \"import sqlite3; [print(s.split(' : ')[0]) for (s,) in "
        "sqlite3.connect('.lake/packages/.declarations-1.sqlite').execute('select shown from found')]\""
    )
    known = {suffix for name in listed.output.split("\n") for suffix in suffixes(name)}
    chosen = steps(project / "PhyslibFrontier", known)
    start = time.monotonic()
    built = sandbox.run("lake build")
    say(f"goals {len(chosen)} | build {built.code}, {time.monotonic() - start:.0f} s")
    if not built.passed:
        sys.exit(built.output[-3000:])

    def lean(name: str, text: str) -> tuple[list[dict], int, float]:
        file = project / f"{name}.lean"
        file.write_text(text, "utf8")
        begin = time.monotonic()
        result = sandbox.run(f"timeout {LIMIT} lake env lean --json {file.name}")
        seconds = time.monotonic() - begin
        file.unlink()
        said = [json.loads(x) for x in result.output.split("\n") if x.startswith('{"')]
        return said, result.code, round(seconds, 1)

    def one(item: tuple[int, tuple[str, int, str]]) -> None:
        number, (path, line, lemma) = item
        text = (project / path).read_text("utf8")
        original = text.split("\n")[line].strip().removeprefix("· ")
        row: dict = {"file": path, "line": line + 1, "lemma": lemma, "step": original}

        def here(said: list[dict], severity: str) -> list[str]:
            return [m["data"] for m in said if m["severity"] == severity and m["pos"]["line"] == at]

        at = line + 1
        shows = variant(text, line, f"(trace_state; {original})")
        said, code, row["seconds"] = lean(f"Hint{number}a", shows)
            f"Hint{number}a", variant(text, line, f"(trace_state; {original})")
        )
        goals = [m for m in here(said, "information") if "⊢" in m]
        if code or not goals:
            row["dropped"] = [m["data"][:300] for m in said if m["severity"] == "error"][:2] or code
            say(json.dumps(row, ensure_ascii=False))
            return
        goal = re.split(r"\n\s*\n", goals[0])[0].split("⊢", 1)[1]
        row["goal"] = " ".join(goal.split())
        shown = sandbox.find_declaration(row["goal"]).output.strip()
        names = [x.split(" : ")[0] for x in shown.split("\n")[::2]]
        row["rank"] = next((n for n, x in enumerate(names, 1) if lemma in suffixes(x)), 0)
        row["search_characters"] = len(shown)
        for key, mathlib in (("own", False), ("mathlib", True)):
            at = line + 1 + mathlib
            said, code, seconds = lean(f"Hint{number}{key}", variant(text, line, "exact?", mathlib))
            errors = [m["data"] for m in said if m["severity"] == "error"]
            tried = [m for m in here(said, "information") if "Try this" in m]
            row[key] = {
                "closed": bool(tried) and not here(said, "error"),
                "seconds": seconds,
                "code": code,
                "suggested": " ".join(tried[0].split())[:300] if tried else None,
                "characters": sum(map(len, tried + errors)),
                "errors": [e[:300] for e in errors[:2]],
            }
        say(json.dumps(row, ensure_ascii=False))

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, list(enumerate(chosen))[shard::shards]))


if __name__ == "__main__":
    main(*(Path(a).resolve() for a in sys.argv[1:4]), *map(int, sys.argv[4:6]))
