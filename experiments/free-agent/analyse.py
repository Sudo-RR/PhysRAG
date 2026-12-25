"""The benchmark's figures, by the plan fixed in README.md before it ran.

Usage: gh run view RUN --log | python analyse.py
"""

import json
import random
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable
from typing import Any

ARMS = ("grep", "text", "combined")
DRAWS = 10_000


def read(lines: Iterable[str]) -> dict[str, dict[str, dict[str, Any]]]:
    """Model, then task, then arm. A repeated run counts once: the first."""
    found: dict[str, dict[str, dict[str, Any]]] = defaultdict(lambda: defaultdict(dict))
    for line in lines:
        start = line.find('{"task": ')
        if start >= 0:
            row = json.loads(line[start:])
            found[row["model"]][row["task"]].setdefault(row["arm"], row)
    return found


def tokens(row: dict[str, Any]) -> int:
    return int(row["input"] + row["output"])


def interval(tasks: list[Any], statistic: Callable[[list[Any]], float]) -> tuple[float, ...]:
    """The statistic and its 95% interval over tasks drawn again with replacement."""
    rng = random.Random(1)  # noqa: S311
    draws = sorted(statistic(rng.choices(tasks, k=len(tasks))) for _ in range(DRAWS))
    return statistic(tasks), draws[DRAWS // 40], draws[-DRAWS // 40 - 1]


def compare(tasks: list[Any], arm: str, base: str) -> str:
    saving = interval(
        tasks, lambda t: 1 - sum(tokens(x[arm]) for x in t) / sum(tokens(x[base]) for x in t)
    )
    solved = interval(
        tasks, lambda t: sum(x[arm]["success"] - x[base]["success"] for x in t) / len(t)
    )
    both = [x for x in tasks if x[arm]["success"] and x[base]["success"]]
    same = 1 - sum(tokens(x[arm]) for x in both) / max(1, sum(tokens(x[base]) for x in both))
    return (
        f"{arm} against {base}: tokens saved {saving[0]:.1%} [{saving[1]:.1%}, {saving[2]:.1%}]; "
        f"solved {solved[0]:+.1%} [{solved[1]:+.1%}, {solved[2]:+.1%}]; "
        f"saved where both solved ({len(both)}) {same:.1%}"
    )


def main() -> None:
    for model, found in sorted(read(sys.stdin).items()):
        whole = [arms for arms in found.values() if len(arms) == len(ARMS)]
        sys.stdout.write(f"\n{model}: {len(whole)} tasks, {len(found) - len(whole)} incomplete\n")
        if not whole:
            continue
        for arm in ARMS:
            rows = [arms[arm] for arms in whole]
            total, right = sum(map(tokens, rows)), sum(row["success"] for row in rows)
            fresh = total - sum(row["cached"] for row in rows)
            sys.stdout.write(
                f"  {arm}: solved {right}, tokens {total}, per solved {total / max(right, 1):.0f}, "
                f"not cached {fresh}, calls {sum(len(row['calls']) for row in rows)}, "
                f"stopped early {sum(row['problem'] is not None for row in rows)}\n"
            )
        for arm, base in (("text", "grep"), ("combined", "grep"), ("combined", "text")):
            sys.stdout.write(f"  {compare(whole, arm, base)}\n")


if __name__ == "__main__":
    main()
