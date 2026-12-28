"""The benchmark's figures, by the plan fixed in README.md before it ran.

Usage: gh run view RUN --log | python analyse.py
"""

import json
import random
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable
from typing import Any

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


def reciprocal(calls: list[Any], tool: str) -> float | None:
    """MRR@10 of a task's calls of one tool: where each shows the declaration asked for."""
    ranks = [rank for name, _, rank in calls if name == tool and rank is not None]
    return sum(1 / r for r in ranks if 0 < r <= 10) / len(ranks) if ranks else None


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
    spent = sum(tokens(x[base]) for x in both)
    same = f"{1 - sum(tokens(x[arm]) for x in both) / spent:.1%}" if both else "-"
    return (
        f"{arm} against {base}: tokens saved {saving[0]:.1%} [{saving[1]:.1%}, {saving[2]:.1%}]; "
        f"solved {solved[0]:+.1%} [{solved[1]:+.1%}, {solved[2]:+.1%}]; "
        f"saved where both solved ({len(both)}) {same}"
    )


def retrieval(tasks: list[Any]) -> str:
    """Each query a model wrote, unaided, averaged within its task and then over tasks."""
    text = []
    for arm in tasks[0]:
        tool = "lookup" if arm.startswith("physrag") else arm
        values = [reciprocal(x[arm]["calls"], tool) for x in tasks]
        found = [value for value in values if value is not None]
        mean, low, high = interval(found, lambda v: sum(v) / len(v))
        text.append(f"{arm} {mean:.3f} [{low:.3f}, {high:.3f}] over {len(found)} tasks")
    return "MRR@10 of each query: " + "; ".join(text)


def repeats(rows: list[dict[str, Any]]) -> int:
    """Calls a task had already made, word for word."""
    return sum(len(r["calls"]) - len({json.dumps(c[:2]) for c in r["calls"]}) for r in rows)


def main() -> None:
    for model, found in sorted(read(sys.stdin).items()):
        names = {arm for arms in found.values() for arm in arms}
        order = [
            a
            for a in ("grep", "find", "physrag", "physrag short", "text", "combined")
            if a in names
        ]
        whole = [arms for arms in found.values() if len(arms) == len(names)]
        sys.stdout.write(f"\n{model}: {len(whole)} tasks, {len(found) - len(whole)} incomplete\n")
        if not whole:
            continue
        for arm in order:
            rows = [arms[arm] for arms in whole]
            total, right = sum(map(tokens, rows)), sum(row["success"] for row in rows)
            fresh = total - sum(row["cached"] for row in rows)
            sys.stdout.write(
                f"  {arm}: solved {right}, tokens {total}, per solved {total / max(right, 1):.0f}, "
                f"not cached {fresh}, calls {sum(len(row['calls']) for row in rows)} "
                f"({repeats(rows)} repeated), "
                f"stopped early {sum(row['problem'] is not None for row in rows)}\n"
            )
        for number, arm in enumerate(order):
            for base in order[:number]:
                sys.stdout.write(f"  {compare(whole, arm, base)}\n")
        if "find" in order:
            sys.stdout.write(f"  {retrieval(whole)}\n")


if __name__ == "__main__":
    main()
