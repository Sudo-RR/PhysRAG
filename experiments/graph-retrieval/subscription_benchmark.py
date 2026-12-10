"""Run the frozen retrieval benchmark with subscription-authenticated Codex CLI.

Usage: python subscription_benchmark.py --phase smoke|remaining
Run smoke first. Remaining refuses to run unless all three smoke sessions pass
the authentication, source tool access, accounting and completion checks.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from agent_harness import INSTRUCTIONS, Backend, Task, arm_tools, parse_answer
from subscription_adapter import CodexSubscription

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = HERE / "results/subscription-agent-v1"
CONFIG = HERE / "subscription-agent-v1.json"


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def aggregate(records):
    result = {}
    for arm in "ABC":
        group = [r for r in records if r["arm"] == arm]
        good = sum(r["success"] for r in group)
        telemetry = bool(group) and all(
            r["usage"] is not None and r.get("turn_status") == "completed" for r in group
        )
        observed = [r["usage"] for r in group if r["usage"] is not None]
        observed_usage = (
            {k: sum(u.get(k, 0) for u in observed) for k in observed[0]} if observed else None
        )
        usage = (
            {k: sum(r["usage"].get(k, 0) for r in group) for k in group[0]["usage"]}
            if telemetry
            else None
        )
        result[arm] = {
            "attempts": len(group),
            "successes": good,
            "usage": usage,
            "observed_usage": observed_usage,
            "telemetry_complete": telemetry,
            "tokens_per_success": {k: v / good for k, v in usage.items()}
            if usage and good
            else None,
            "tool_calls": sum(r["tool_calls"] for r in group),
            "tool_response_bytes": sum(r["tool_response_bytes"] for r in group),
            "source_files_inspected": sum(len(r["source_files_inspected"]) for r in group),
            "wall_seconds": sum(r["wall_seconds"] for r in group),
        }
    return result


def prepare(backend):
    frozen = yaml.safe_load(
        (REPO / "benchmarks/lookup-evaluation-v1.yaml").read_text(encoding="utf-8")
    )
    for entry in frozen["queries"]:
        actual = hashlib.sha256((REPO / entry["path"]).read_bytes()).hexdigest()
        if actual != entry["sha256"]:
            raise RuntimeError("Frozen query digest mismatch: " + entry["path"])
    manifest = backend.plain._index.manifest
    if manifest["digest"] != frozen["index"]["digest"]:
        raise RuntimeError("Frozen index digest mismatch")
    if backend.commits != frozen["index"]["commits"]:
        raise RuntimeError("Frozen source revision mismatch")
    from physrag.lookup.quality import load_known_answers

    modules = {
        (str(r[0]), str(r[4])): str(r[1]).removesuffix(".lean").replace("/", ".")
        for r in backend.plain._index.rows
    }
    quotas = [
        ("mathlib-undergrad", 2, "concept"),
        ("mathlib-overview", 2, "concept"),
        ("mathlib-1000", 2, "formal"),
        ("mathlib-100", 1, "formal"),
        ("physlib-api-maps", 3, "physics"),
    ]
    tasks = []
    for name, n, category in quotas:
        path = REPO / f"benchmarks/query-sets/{name}.yaml"
        known = [q for q in load_known_answers(path, backend.plain.order) if q.held_out]
        known.sort(key=lambda q: hashlib.sha256(("20261210:" + q.id).encode()).hexdigest())
        for q in known:
            source = "mathlib" if q.library == "mathlib" else "physlib"
            answers = {a: modules[source, a] for a in q.answers if (source, a) in modules}
            if not answers:
                continue
            tasks.append(
                {
                    "id": q.id,
                    "prompt": "Find the declaration for: " + q.query,
                    "library": q.library,
                    "answers": answers,
                    "category": category,
                    "file": str(path.relative_to(REPO)),
                }
            )
            n -= 1
            if n == 0:
                break
        if n:
            raise RuntimeError("Insufficient eligible frozen tasks")
    config = {
        "version": 1,
        "sampling_status": "proposed",
        "seed": 20261210,
        "sampling": (
            "SHA256(seed:ID) ascending within predeclared file quotas; "
            "held-out, indexed answers only"
        ),
        "model": "gpt-6.2-sol",
        "effort": "medium",
        "max_tool_calls": 20,
        "max_tool_bytes": 64000,
        "max_seconds": 240,
        "instructions": INSTRUCTIONS,
        "source_commits": backend.commits,
        "index_digest": manifest["digest"],
        "frozen_config_digest": digest(REPO / "benchmarks/lookup-evaluation-v1.yaml"),
        "graph_digest": json.loads((REPO / "runs/graph-prod/manifest.json").read_text())["digest"],
        "cli_version": subprocess.check_output(
            ["codex.cmd", "--version"],  # noqa: S607 - installed CLI only
            text=True,
        ).strip(),
        "repository_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - local metadata only
            cwd=REPO,
            text=True,
        ).strip(),
        "arms": {
            "A": ["grep", "read"],
            "B": ["grep", "read", "lookup"],
            "C": ["grep", "read", "graph-ranked lookup"],
        },
        "tasks": tasks,
    }
    if CONFIG.exists():
        old = json.loads(CONFIG.read_text(encoding="utf-8"))
        # Repo HEAD can advance when the experiment's own artifacts are committed.
        config["repository_revision"] = old["repository_revision"]
        if old != config:
            raise RuntimeError("Experimental config changed; do not overwrite")
    else:
        write(CONFIG, config)
    return config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["smoke", "remaining"], required=True)
    parser.add_argument("--resume", action="store_true", help="Skip recorded attempts; never rerun")
    args = parser.parse_args()
    # Local embeddings only. No model downloads or network embedding services.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    OUT.mkdir(parents=True, exist_ok=True)
    backend = Backend(
        REPO / "runs/eval-index",
        REPO / "runs/cache",
        REPO,
        REPO / "runs/graph-prod",
        {
            "mathlib": REPO / "runs/cache/snapshots/repos/mathlib4-706f8f1b03c7a7ae.git",
            "physlib": REPO / "runs/cache/snapshots/repos/physlib-21048b5ced9e4fd5.git",
        },
    )
    config = prepare(backend)
    # Prove the pinned source repositories work before spending subscription allowance.
    for source, revision in backend.commits.items():
        backend._git(source, "cat-file", "-e", revision + "^{commit}")
    if not backend.grep("theorem", "mathlib").strip():
        raise RuntimeError("Pinned source grep failed preflight")
    if not backend.read("Mathlib/Analysis/SpecialFunctions/Log/Basic.lean", 1).strip():
        raise RuntimeError("Pinned source read failed preflight")
    if args.phase == "remaining":
        smoke = json.loads((OUT / "smoke-gate.json").read_text())
        if not smoke["passed"]:
            raise RuntimeError("Smoke gate did not pass")
    rows = config["tasks"][:1] if args.phase == "smoke" else config["tasks"][1:]
    records = []
    for _task_number, row in enumerate(rows):
        task = Task(
            row["id"], row["prompt"], row["library"], frozenset(row["answers"]), row["answers"]
        )
        # Rotate order by frozen task position to reduce order/cache bias.
        index = config["tasks"].index(row)
        order = "ABC"[index % 3 :] + "ABC"[: index % 3]
        for arm in order:
            target = OUT / f"{task.id}-{arm}.json"
            if target.exists():
                if args.resume:
                    continue
                raise RuntimeError("Refusing to rerun an existing attempt: " + target.name)
            with tempfile.TemporaryDirectory(
                prefix="physrag-agent-", ignore_cleanup_errors=True
            ) as empty:
                adapter = CodexSubscription(Path(empty), target.with_suffix(".jsonl"))
                try:
                    preflight = adapter.preflight()
                    if config["model"] not in [m["model"] for m in preflight["models"]["data"]]:
                        raise RuntimeError("Requested model unavailable")
                    write(OUT / f"{task.id}-{arm}-preflight.json", preflight)
                    settings = dict(config, empty_cwd=Path(empty))
                    record = adapter.run(task, arm, arm_tools(arm, backend), INSTRUCTIONS, settings)
                finally:
                    adapter.close()
            answer = parse_answer(record.get("final_text"))
            record["answer"] = answer
            record["success"] = bool(
                answer and answer[0] in task.accepted and task.modules.get(answer[0]) == answer[1]
            )
            # Preserve original answer criterion; separately report required source inspection.
            record["read_source"] = bool(record["source_files_inspected"])
            write(target, record)
            records.append(record)
            sys.stdout.write(
                json.dumps(
                    {
                        k: record[k]
                        for k in (
                            "task",
                            "arm",
                            "success",
                            "tool_calls",
                            "usage",
                            "error",
                            "wall_seconds",
                        )
                    }
                )
                + "\n"
            )
            sys.stdout.flush()
            if record["error"] or record["usage"] is None or not record["tool_calls"]:
                write(
                    OUT / "stopped.json",
                    {"reason": "Execution/accounting gate failed", "task": task.id, "arm": arm},
                )
                if args.phase == "smoke":
                    write(OUT / "smoke-gate.json", {"passed": False, "records": records})
                raise RuntimeError("STOP: execution/accounting gate failed")
    if args.phase == "smoke":
        passed = len(records) == 3 and all(r["read_source"] for r in records)
        write(OUT / "smoke-gate.json", {"passed": passed, "records": records})
        if not passed:
            raise RuntimeError("STOP: smoke source inspection failed")
    all_records = []
    for path in OUT.glob("*.json"):
        value = json.loads(path.read_text(encoding="utf-8"))
        if "arm" in value and "success" in value:
            all_records.append(value)
    write(OUT / "summary.json", aggregate(all_records))


if __name__ == "__main__":
    main()
