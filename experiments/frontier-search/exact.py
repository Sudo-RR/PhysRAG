"""What each Frontier declaration really uses, from City's graph, against the reading of its source.

Usage: python exact.py WORK_DIR BUNDLE   (a City bundle.json that holds Frontier; after prepare.py)

Lean moves parts of a declaration into generated ones (`f._proof_1`, `_private.M.0.f`). Their
references count as the declaration's own: the longest prefix that the source declares.
"""

import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from common import load, save, say

from physrag.graph.city import open_bundle

PRIVATE = re.compile(r"^_private\..*?\.0\.")
MAX_USERS = 25


def owner(name: str, declared: set[str]) -> str | None:
    """The source declaration a kernel name belongs to."""
    name = PRIVATE.sub("", name)
    while name not in declared:
        if "." not in name:
            return None
        name = name.rsplit(".", 1)[0]
    return name


def main(work: Path, bundle_file: Path) -> None:
    library = {row[1]: row[0] for row in load(work / "corpus.json")}
    declared = {name for name, source in library.items() if source == "frontier"}
    bundle = open_bundle(bundle_file)
    frontier = next(entry for entry in bundle.libraries if entry.source == "frontier")
    uses: dict[str, dict[str, int]] = defaultdict(dict)
    unowned = set()
    for shard in bundle.shards(frontier):
        for edge in shard["dependencies"]:
            source = owner(edge["from"], declared)
            if source is None:
                unowned.add(edge["from"])
                continue
            name = edge["to"]
            target = name if name in library else owner(name, declared)
            if target and target != source:
                typed = int(edge["from"] == source and edge["referenceKind"] == "type")
                uses[source][target] = max(typed, uses[source].get(target, 0))
    save(work / "uses-exact.json", uses)

    rough = {name: set(used) for name, used in load(work / "targets.json")["uses"].items()}
    exact = {name: set(uses[name]) for name in uses}
    both = sorted(set(rough) & set(exact))
    users = Counter(u for name in both for u in exact[name])
    say(f"{len(declared)} declared, {len(exact)} with references; {len(unowned)} kernel names left")
    for label, rare in (("all links", False), (f"links to names <= {MAX_USERS} use", True)):
        a = {(n, u) for n in both for u in rough[n] if u in library}
        b = {(n, u) for n in both for u in exact[n]}
        if rare:
            a = {link for link in a if users[link[1]] <= MAX_USERS}
            b = {link for link in b if users[link[1]] <= MAX_USERS}
        say(f"{label}: source reading {len(a)}, Lean {len(b)}, in both {len(a & b)}")
        say(f"  reading missed {1 - len(a & b) / len(b):.1%}; {1 - len(a & b) / len(a):.1%} of its")
        say(f"  links are not in Lean's; Lean's go to {dict(Counter(library[u] for _, u in b))}")
        say("  examples only Lean has:", *(f"{n} -> {u};" for n, u in sorted(b - a)[::4001][:5]))
        say(
            "  examples only the reading has:",
            *(f"{n} -> {u};" for n, u in sorted(a - b)[::701][:5]),
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
