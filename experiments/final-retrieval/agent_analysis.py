"""Offline, fail-closed audit and matched-cohort expenditure analysis."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from physrag.dense.index import DenseIndex
from physrag.dense.store import live_index
from physrag.lookup.context import ContextEngine

HERE = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def aggregate(rows):
    complete = all(r["telemetry_complete"] and r["usage"] for r in rows)
    usage = {
        k: sum((r.get("usage") or {}).get(k, 0) for r in rows)
        for k in (
            "inputTokens",
            "cachedInputTokens",
            "cacheWriteInputTokens",
            "outputTokens",
            "reasoningOutputTokens",
            "totalTokens",
        )
    }
    accepted = sum(r["success"] for r in rows)
    return {
        "attempts": len(rows),
        "accepted": accepted,
        "telemetry_complete": complete,
        "reported_tokens_sum": usage,
        "sum_is_lower_bound": not complete,
        "tokens_per_accepted": usage["totalTokens"] / accepted if complete and accepted else None,
        "uncached_input_plus_output_per_accepted": (
            usage["inputTokens"] - usage["cachedInputTokens"] + usage["outputTokens"]
        )
        / accepted
        if complete and accepted
        else None,
        "tool_calls": sum(r["tool_calls"] for r in rows),
        "response_bytes": sum(r["tool_response_bytes"] for r in rows),
        "wall_seconds": sum(r["wall_seconds"] for r in rows),
        "source_file_inspections": sum(len(r.get("source_files_inspected", [])) for r in rows),
    }


def bootstrap(blocks, arm):
    rng = np.random.default_rng(20261211)
    draws = rng.integers(0, len(blocks), (2000, len(blocks)))
    intervals = {}
    for metric in ("totalTokens", "uncached_input_plus_output"):
        costs = {}
        for a in ("A", arm):
            tokens = np.array(
                [
                    b[a]["usage"]["totalTokens"]
                    if metric == "totalTokens"
                    else b[a]["usage"]["inputTokens"]
                    - b[a]["usage"]["cachedInputTokens"]
                    + b[a]["usage"]["outputTokens"]
                    for b in blocks
                ]
            )
            success = np.array([b[a]["success"] for b in blocks], dtype=float)
            denominators = success[draws].sum(axis=1)
            costs[a] = np.divide(
                tokens[draws].sum(axis=1),
                denominators,
                out=np.full(len(draws), np.nan),
                where=denominators > 0,
            )
        savings = 1 - costs[arm] / costs["A"]
        finite = savings[np.isfinite(savings)]
        intervals[metric] = {
            "savings_ci95": np.quantile(finite, [0.025, 0.975]).tolist(),
            "valid_resamples": len(finite),
        }
    return intervals


def audit_record(path, task, config, engine):
    r = json.loads(path.read_text(encoding="utf-8"))
    events = [
        json.loads(s) for s in path.with_suffix(".jsonl").read_text(encoding="utf-8").splitlines()
    ]
    client = [e["message"] for e in events if e["direction"] == "client"]
    server = [e["message"] for e in events if e["direction"] == "server"]
    start = next(m for m in client if m.get("method") == "thread/start")
    params = start["params"]
    require(params["baseInstructions"] == config["instructions"], "Instruction mismatch")
    require(params["environments"] == [] and params["ephemeral"], "Session isolation")
    require(params["allowProviderModelFallback"] is False, "Model fallback")
    require(params["model"] == config["model"], "Model mismatch")
    require(params["config"]["model_reasoning_effort"] == config["effort"], "Effort")
    require(params["config"]["web_search"] == "disabled", "Web access")
    names = [t["name"] for t in params["dynamicTools"]]
    require(names == config["arms"][r["arm"]], "Tool exposure mismatch")
    session = next(m["result"] for m in server if m.get("id") == start["id"])
    require(session["instructionSources"] == [], "Inherited instructions")
    require(session["runtimeWorkspaceRoots"] == [], "Workspace access")
    require(session["sandbox"]["networkAccess"] is False, "Network access")
    require(session["thread"]["id"] == r["thread_id"], "Session mismatch")
    require(session["model"] == config["model"], "Resolved model")
    require(session["reasoningEffort"] == config["effort"], "Resolved effort")
    turn = next(m["params"] for m in client if m.get("method") == "turn/start")
    require(turn["input"] == [{"type": "text", "text": task["prompt"]}], "Prompt mismatch")
    calls = [m for m in server if m.get("method") == "item/tool/call"]
    require(len(calls) == r["tool_calls"] <= config["max_tool_calls"], "Tool count")
    responses = {m["id"]: m["result"] for m in client if "contentItems" in m.get("result", {})}
    size, packets, signatures, reads, errors = 0, 0, 0, set(), 0
    for call in calls:
        p = call["params"]
        require(p["tool"] in names, "Unexpected tool")
        text = "".join(x.get("text", "") for x in responses[call["id"]]["contentItems"])
        size += len(text.encode("utf-8"))
        if not text or text.startswith("error:"):
            errors += 1
            continue
        if p["tool"] == "read":
            reads.add(p["arguments"]["path"])
        if p["tool"] not in ("context", "lookup_context"):
            continue
        value = json.loads(text)
        context = value.get("context", value)
        require(len(text.encode()) <= p["arguments"].get("budget", 8000), "Packet overflow")
        require(context["bytes"] == len(text.encode()), "Self-count mismatch")
        require(context["graph"] == config["graph_digest"], "Graph identity mismatch")
        for name, prerequisite in context["prerequisites"].items():
            require(
                any(
                    engine.evidence(i).signature == prerequisite["signature"]
                    and engine.evidence(i).module == prerequisite["module"]
                    for i in engine.rows(name)
                ),
                "Incorrect prerequisite signature",
            )
        for declaration in context["declarations"]:
            require(
                all(name in context["prerequisites"] for name in declaration["prerequisites"]),
                "Unresolved prerequisite reference",
            )
        packets += 1
        for declaration in context["declarations"]:
            source = declaration["source"]
            candidates = [
                i
                for i in engine.rows(declaration["name"])
                if engine.index.rows[i][1:3] == [source["path"], source["line"]]
            ]
            require(len(candidates) == 1, "Ambiguous evidence identity")
            row = candidates[0]
            evidence = engine.evidence(row)
            require(declaration["signature"] == evidence.signature, "Truncated signature")
            require(declaration["module"] == evidence.module, "Incorrect module")
            require(declaration["import"] == "import " + evidence.module, "Incorrect import")
            require(
                source["commit"] == config["source_commits"][engine.index.rows[row][0]],
                "Incorrect source revision",
            )
            signatures += 1
    require(size == r["tool_response_bytes"] <= config["max_tool_bytes"], "Byte accounting")
    totals = [
        m["params"]["tokenUsage"]["total"]
        for m in server
        if m.get("method") == "thread/tokenUsage/updated"
    ]
    require(totals and totals[-1] == r["usage"] and r["telemetry_complete"], "Final telemetry")
    usage = r["usage"]
    require(usage["totalTokens"] == usage["inputTokens"] + usage["outputTokens"], "Token sum")
    require(0 <= usage["cachedInputTokens"] <= usage["inputTokens"], "Cached subset")
    require(0 <= usage["reasoningOutputTokens"] <= usage["outputTokens"], "Reasoning subset")
    answer = r.get("answer")
    require(
        r["success"] == bool(answer and task["answers"].get(answer[0]) == answer[1]),
        "Acceptance mismatch",
    )
    for message in server:
        if message.get("method") in ("item/started", "item/completed"):
            require(
                message["params"]["item"]["type"]
                not in ("commandExecution", "mcpToolCall", "webSearch", "fileChange"),
                "Forbidden native item",
            )
    preflight = json.loads(
        path.with_name(path.stem + "-preflight.json").read_text(encoding="utf-8")
    )
    require(preflight["authentication"] == "chatgpt", "Subscription authentication")
    limits = preflight["limits"]
    require(limits["ordinaryUsageAllowed"] is True, "Allowance unavailable")
    credits = limits["rateLimits"]["credits"]
    require(not credits["hasCredits"] and not credits["unlimited"], "Overflow credits")
    r["source_files_inspected"] = sorted(reads)
    return r, {
        "task": r["task"],
        "arm": r["arm"],
        "packets": packets,
        "signatures": signatures,
        "tool_errors": errors,
        "raw_sha256": hashlib.sha256(path.with_suffix(".jsonl").read_bytes()).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads((HERE / "agent-config.json").read_text(encoding="utf-8"))
    engine = ContextEngine(DenseIndex(live_index(args.assets / "v2-index"), verify=True))
    rows, checks = [], []
    for task in config["tasks"]:
        for arm in "ABCD":
            path = HERE / "results/agent" / f"{task['id']}-{arm}.json"
            if path.exists():
                r, check = audit_record(path, task, config, engine)
                rows.append(r)
                checks.append(check)
    require(len({r["thread_id"] for r in rows}) == len(rows), "Reused session")
    blocks = [{r["arm"]: r for r in rows if r["task"] == t["id"]} for t in config["tasks"]]
    paired = [b for b in blocks if set(b) == set("ABCD")]
    matched = [r for b in paired for r in b.values()]
    tail = [r for r in rows if r not in matched]
    setup = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in (HERE / "results/setup-invalid-reranker").glob("*.json")
        if "task" in json.loads(p.read_text(encoding="utf-8"))
        and "usage" in json.loads(p.read_text(encoding="utf-8"))
    ]
    gates = [
        json.loads(p.read_text(encoding="utf-8"))
        for p in (HERE / "results/agent").glob("backend-ready-*.json")
    ]
    result = {
        "backend_gates": {
            "count": len(gates),
            "seconds": sum(g["seconds"] for g in gates),
            "rerank_seconds": sum(g["rerank_seconds"] for g in gates),
            "note": "Local CPU setup, excluded from per-task wall time; no model turns",
        },
        "audit_passed": True,
        "checks": checks,
        "paired_tasks": len(paired),
        "matched": {a: aggregate([b[a] for b in paired]) for a in "ABCD"},
        "intervals": {a: bootstrap(paired, a) for a in "BCD"},
        "all_main_attempts": aggregate(rows),
        "unmatched_tail": aggregate(tail),
        "invalid_setup": aggregate(setup),
        "whole_execution": aggregate(setup + rows),
        "categories": {
            c: {
                a: aggregate(
                    [
                        b[a]
                        for b in paired
                        if next(t["category"] for t in config["tasks"] if t["id"] == b[a]["task"])
                        == c
                    ]
                )
                for a in "ABCD"
            }
            for c in ("concept", "formal", "physics")
        },
    }
    (HERE / "results/agent/audited-analysis.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
