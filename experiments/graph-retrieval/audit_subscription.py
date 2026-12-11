"""Reconcile saved records with CLI events; no inference or network access."""

from __future__ import annotations

import hashlib
import json

from agent_harness import parse_answer
from subscription_benchmark import CONFIG, OUT, REPO, aggregate, write


def raw_events(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def expenditure(events):
    server = [e["message"] for e in events if e["direction"] == "server"]
    tokens = [
        m["params"]["tokenUsage"]["total"]
        for m in server
        if m.get("method") == "thread/tokenUsage/updated"
    ]
    calls = [m for m in server if m.get("method") == "item/tool/call"]
    responses = [
        e["message"]["result"]["contentItems"]
        for e in events
        if e["direction"] == "client" and "result" in e["message"]
    ]
    sizes = [
        len(c["text"].encode("utf-8"))
        for items in responses
        for c in items
        if c["type"] == "inputText"
    ]
    completed = any(m.get("method") == "turn/completed" for m in server)
    timestamps = [m["emittedAtMs"] for m in server if "emittedAtMs" in m]
    return {
        "observed_usage": tokens[-1] if tokens else None,
        "tool_calls": len(calls),
        "tool_response_bytes": sum(sizes),
        "turn_completed": completed,
        "server_event_span_seconds": (max(timestamps) - min(timestamps)) / 1000
        if timestamps
        else None,
    }


def main():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    records = []
    sessions = []
    for task in config["tasks"]:
        for arm in "ABC":
            path = OUT / f"{task['id']}-{arm}.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            events = raw_events(path.with_suffix(".jsonl"))
            spent = expenditure(events)
            finals = [
                e["message"]["params"]["item"].get("text", "")
                for e in events
                if e["direction"] == "server"
                and e["message"].get("method") == "item/completed"
                and e["message"]["params"]["item"]["type"] == "agentMessage"
            ]
            answer = parse_answer(finals[-1] if finals else None)
            success = bool(answer and task["answers"].get(answer[0]) == answer[1])
            if record["success"] != success or record["answer"] != (
                list(answer) if answer else None
            ):
                raise RuntimeError("Answer-scoring discrepancy: " + path.name)
            if record["usage"] != spent["observed_usage"]:
                raise RuntimeError("Usage discrepancy: " + path.name)
            if record["tool_calls"] != spent["tool_calls"]:
                raise RuntimeError("Tool-call discrepancy: " + path.name)
            if record["tool_response_bytes"] != spent["tool_response_bytes"]:
                raise RuntimeError("Response-byte discrepancy: " + path.name)
            for e in events:
                m = e["message"]
                if e["direction"] == "client" and m.get("method") == "thread/start":
                    expected_tools = {"grep", "read"} if arm == "A" else {"grep", "read", "lookup"}
                    if {t["name"] for t in m["params"]["dynamicTools"]} != expected_tools:
                        raise RuntimeError("Tool-set discrepancy")
                    if m["params"]["baseInstructions"] != config["instructions"]:
                        raise RuntimeError("Instruction discrepancy")
                if (
                    e["direction"] == "client"
                    and m.get("method") == "turn/start"
                    and m["params"]["input"] != [{"type": "text", "text": task["prompt"]}]
                ):
                    raise RuntimeError("Task-prompt discrepancy")
                if e["direction"] == "server" and m.get("method") == "item/tool/call":
                    if m["params"]["tool"] not in ("grep", "read", "lookup"):
                        raise RuntimeError("Unexpected exposed tool")
                    if arm == "A" and m["params"]["tool"] == "lookup":
                        raise RuntimeError("Retrieval exposed to control")
                if (
                    e["direction"] == "server"
                    and isinstance(m.get("result"), dict)
                    and "thread" in m["result"]
                ):
                    r = m["result"]
                    if r["model"] != config["model"] or r["reasoningEffort"] != config["effort"]:
                        raise RuntimeError("Model configuration discrepancy")
                    if (
                        r["instructionSources"]
                        or r["thread"]["environments"]
                        or r["sandbox"]["networkAccess"]
                    ):
                        raise RuntimeError("Session isolation discrepancy")
                if (
                    e["direction"] == "server"
                    and m.get("method") == "item/completed"
                    and m["params"]["item"]["type"]
                    in (
                        "commandExecution",
                        "mcpToolCall",
                        "webSearch",
                        "fileChange",
                    )
                ):
                    raise RuntimeError("Unexpected alternative retrieval or execution")
            sessions.append(record["thread_id"])
            records.append(record)
    if len(set(sessions)) != 30:
        raise RuntimeError("Sessions were reused")
    summary = aggregate(records)
    write(OUT / "summary.json", summary)
    setup = []
    for path in sorted((OUT / "setup-failures").glob("*.jsonl")):
        setup.append(dict(file=path.name, **expenditure(raw_events(path))))
    all_usage = [r["usage"] for r in records if r["usage"]] + [
        r["observed_usage"] for r in setup if r["observed_usage"]
    ]
    observed = {k: sum(u.get(k, 0) for u in all_usage) for k in all_usage[0]}
    all_by_arm = {}
    for arm in "ABC":
        primary = [r for r in records if r["arm"] == arm]
        overhead = setup if arm == "A" else []
        observed_arm = [r["usage"] for r in primary if r["usage"]] + [
            s["observed_usage"] for s in overhead if s["observed_usage"]
        ]
        all_by_arm[arm] = {
            "attempts_including_setup": len(primary) + len(overhead),
            "successes": sum(r["success"] for r in primary),
            "observed_usage": {k: sum(u.get(k, 0) for u in observed_arm) for k in observed_arm[0]},
            "usage_complete": summary[arm]["telemetry_complete"] and not overhead,
            "tool_calls": sum(r["tool_calls"] for r in primary + overhead),
            "tool_response_bytes": sum(r["tool_response_bytes"] for r in primary + overhead),
        }
    manifest = json.loads(
        (REPO / "runs/eval-index/20261208T220237146377Z/manifest.json").read_text()
    )
    verified = []
    for name, expected in manifest["files"].items():
        with (REPO / "runs/eval-index/20261208T220237146377Z" / name).open("rb") as file:
            actual = "sha256:" + hashlib.file_digest(file, "sha256").hexdigest()
        if actual != expected:
            raise RuntimeError("Index file integrity mismatch: " + name)
        verified.append(name)
    write(
        OUT / "audit.json",
        {
            "pairs": 30,
            "distinct_fresh_sessions": 30,
            "raw_records_reconciled": True,
            "index_files_verified": verified,
            "setup_attempts": setup,
            "all_attempts_observed_usage": observed,
            "all_attempts_usage_complete": False,
            "all_attempts_by_arm": all_by_arm,
            "limitations": [
                "One primary B attempt ended before turn completion: its latest token snapshot "
                "is incomplete. One setup attempt has no reported token snapshot at all. "
                "All-attempt observed totals are lower bounds, not complete consumption.",
                "No response-byte to token conversion was used.",
            ],
        },
    )
    print(json.dumps(summary, indent=2))  # noqa: T201 - local audit CLI output


if __name__ == "__main__":
    main()
