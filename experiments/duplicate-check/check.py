"""Which lemmas of PhyslibFrontier one existing lemma proves, by Lean's `exact?`.

Usage: python check.py WRITER_FOLDER PROJECT STATE KNOWN_REF|- SHARD SHARDS

With a ref of known.tsv, only the files with its duplicates; with `-`, every file, by shard. All
Lean runs in the Writer's Docker sandbox. One JSON line a lemma, and one a file.
"""

import csv
import json
import re
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIMIT = 1500
LEMMA = re.compile(r"(?:@\[[^\]]*\]\s*)*(?:(?:private|protected|nonrec)\s+)*(?:lemma|theorem)\b")
TOKEN = re.compile(r"--[^\n]*|/-.*?-/|:=|[()\[\]{}⦃⦄⟨⟩]|\n(?=\S)", re.DOTALL)
GENERAL = {
    "rfl",
    "Iff.rfl",
    "Eq.refl",
    "HEq.rfl",
    "Iff.refl",
    "Eq.symm",
    "Iff.symm",
    "Eq.trans",
    "Iff.trans",
    "Eq.mpr",
    "Eq.mp",
    "Iff.mp",
    "Iff.mpr",
    "And.intro",
    "And.left",
    "And.right",
    "congrArg",
    "congrFun",
    "trivial",
    "id",
    "of_eq_true",
    "Eq.le",
    "Eq.ge",
    "ne_of_eq_of_ne",
}


def say(row: dict) -> None:
    sys.stdout.write(json.dumps(row, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def tried(text: str, names: list[tuple[int, str]]) -> tuple[str, dict[int, str]]:
    """The file with `by exact?` as the proof of each lemma, and which line tries which."""
    starts = [0]
    for line in text.split("\n"):
        starts.append(starts[-1] + len(line) + 1)
    out, done, where = "", 0, {}
    for line, name in names:
        begin = starts[line - 1]
        if begin < done or not LEMMA.match(text, begin):
            continue
        depth, proof = 0, None
        for token in TOKEN.finditer(text, begin + 1):
            if token[0] == ":=" and depth == 0:
                proof = token.start()
                break
            if token[0] == "\n":
                break
            depth += (token[0] in "([{⦃⟨") - (token[0] in ")]}⦄⟩")
        if proof is None or re.search(r"\b(let|have)\b", text[begin:proof]):
            continue
        following = re.compile(r"\n(?=\S)").search(text, proof)
        end = following.start() if following else len(text)
        out += text[done:proof] + "\n  := by exact?\n"
        where[out.count("\n")] = name
        done = end
    out += text[done:]
    imports = re.search(r"^(public )?import ", out, re.MULTILINE)
    if imports is None:
        return "", {}
    public = "public " if re.search(r"^module\b", out[: imports.start()], re.MULTILINE) else ""
    extra = f"{public}import Mathlib\n{public}import Physlib\n"
    out = out[: imports.start()] + extra + out[imports.start() :]
    return out, {line + 2: name for line, name in where.items()}


def flagged(suggestion: str) -> bool:
    """Whether the term uses a lemma that says something, not only `rfl`, hypotheses and so on."""
    used = re.findall(
        r"[^\W\d][\w.'!?₀-₉]*", re.sub(r"\.\d+\b", "", suggestion.split("exact", 1)[-1])
    )
    return any(("." in x or "_" in x) and x.lstrip("@") not in GENERAL for x in used)


def main(writer: Path, project: Path, state: Path, ref: str, shard: int, shards: int) -> None:
    sys.path.insert(0, str(writer / "writer"))
    from declarations import declarations
    from sandbox import Sandbox

    cfg = tomllib.loads((writer / "writer.toml").read_text("utf8"))
    reviewer = tomllib.loads((writer.parent / "Reviewer/reviewer.toml").read_text("utf8"))
    sandbox = Sandbox(cfg, reviewer["dependencies"], project, state)
    sandbox.prepare_dependencies()
    rows = csv.reader((HERE / "known.tsv").read_text("utf8").splitlines()[1:], delimiter="\t")
    known = {new.split(".")[-1] for new, _, at, _ in rows if at == ref}
    files = []
    for path in sorted((project / "PhyslibFrontier").rglob("*.lean")):
        text = path.read_text("utf8")
        names = [(line, name) for line, name, *_ in declarations(text)]
        if ref == "-" or known & {name.split(".")[-1] for _, name in names}:
            files.append((path, text, names))
    files = files[shard::shards]
    began = time.monotonic()
    built = sandbox.run("lake build")
    say({"build": built.code, "seconds": round(time.monotonic() - began), "files": len(files)})
    if not built.passed:
        sys.exit(built.output[-3000:])

    def one(item: tuple[int, tuple[Path, str, list[tuple[int, str]]]]) -> None:
        number, (path, text, names) = item
        changed, where = tried(text, names)
        shown = path.relative_to(project).as_posix()
        if not where:
            return
        file = project / f"Duplicate{number}.lean"
        file.write_text(changed, "utf8")
        began = time.monotonic()
        result = sandbox.run(f"timeout {LIMIT} lake env lean --json {file.name}")
        seconds = round(time.monotonic() - began, 1)
        file.unlink()
        said = [json.loads(x) for x in result.output.split("\n") if x.startswith('{"')]
        for line, name in where.items():
            here = [m for m in said if m["pos"]["line"] == line]
            found = [m["data"] for m in here if "Try this" in m["data"]]
            errors = [m["data"][:200] for m in here if m["severity"] == "error"]
            suggestion = " ".join(found[0].split())[:500] if found and not errors else None
            row = {"lemma": name, "file": shown, "suggestion": suggestion, "errors": errors[:1]}
            say(row | {"flagged": bool(suggestion) and flagged(suggestion)})
        other = [m["data"][:200] for m in said if m["severity"] == "error"]
        say(
            {"checked": shown, "lemmas": len(where), "seconds": seconds, "code": result.code}
            | {"first_error": other[:1]}
        )

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(one, enumerate(files)))


if __name__ == "__main__":
    main(*(Path(a).resolve() for a in sys.argv[1:4]), sys.argv[4], *map(int, sys.argv[5:7]))
