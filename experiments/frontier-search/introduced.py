"""When each Frontier declaration reached main, as the position of the commit in main's history.

Usage: python introduced.py WORK_DIR FRONTIER_CLONE   (after records.py; needs the full history)
"""

import re
import subprocess
import sys
from pathlib import Path

from common import load, save, say

from physrag.benchmark.baseline_a import declarations

work, clone = map(Path, sys.argv[1:3])
CHANGED = re.compile(r"^:\d+ \d+ \w+ (\w+) [AMRC]\d*\t(?:.*\t)?(PhyslibFrontier/.*\.lean)$")


def git(*arguments: str) -> str:
    command = ["git", "-c", "core.quotepath=off", "-C", str(clone), *arguments]
    return subprocess.run(command, capture_output=True, check=True).stdout.decode("utf8")  # noqa: S603


first: dict[str, int] = {}
history = git(
    "log", "--first-parent", "--reverse", "-m", "--raw", "--no-abbrev", "--root", "--format=@%H"
)
position = 0
for line in history.splitlines():
    if line.startswith("@"):
        position += 1
    elif change := CHANGED.match(line):
        for declaration in declarations(git("cat-file", "blob", change[1])):
            first.setdefault(declaration.name, position)
names = [row[3] for row in load(work / "records-frontier.json")]
missing = [name for name in names if name not in first]
save(work / "introduced.json", {name: first[name] for name in names if name in first})
say(
    position,
    "commits on main |",
    len(names) - len(missing),
    "dated |",
    len(missing),
    "not",
    missing,
)
