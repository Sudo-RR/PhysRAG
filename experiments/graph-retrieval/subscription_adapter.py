"""Subscription-only Codex CLI transport; no provider HTTP calls or credentials copied.

The app-server's stdio interface is local to this process. Dynamic tools require
the versioned experimentalApi capability; fail closed if it is unavailable.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import tomllib
from pathlib import Path
from typing import Any

DISABLED = (
    "shell_tool",
    "apps",
    "plugins",
    "hooks",
    "multi_agent",
    "browser_use",
    "computer_use",
    "image_generation",
    "memories",
    "skill_search",
    "code_mode",
    "view_image",
    "sleep_tool",
    "goals",
    "workspace_dependencies",
)


class CodexSubscription:
    """One local CLI process per fresh task session, with no environment access."""

    def __init__(self, cwd: Path, raw: Path):
        cli = shutil.which("codex.cmd") or shutil.which("codex")
        if not cli:
            raise RuntimeError("Codex CLI is not installed")
        # Launch the native CLI directly, avoiding cmd/node wrapper descendants.
        native = list(
            (Path(cli).parent / "node_modules/@openai/codex/node_modules").glob(
                "@openai/codex-win32-*/vendor/*/bin/codex.exe"
            )
        )
        if os.name == "nt" and len(native) == 1:
            cli = str(native[0])
        config_path = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
        config = (
            tomllib.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
        )
        args = [cli, "app-server"]
        for feature in DISABLED:
            args += ["-c", f"features.{feature}=false"]
        args += [
            "-c",
            'web_search="disabled"',
            "-c",
            'model_provider="openai"',
            "-c",
            'forced_login_method="chatgpt"',
            "-c",
            "project_doc_max_bytes=0",
            "-c",
            "features.code_mode_host=true",
            "-c",
            "features.skip_host_skill_discovery=true",
            "-c",
            "features.omit_skill_descriptions=true",
        ]
        for name in config.get("mcp_servers", {}):
            args += ["-c", f"mcp_servers.{name}.enabled=false"]
        # Never use an inherited API key, alternative provider, or OAuth override.
        env = {
            k: v
            for k, v in os.environ.items()
            if not any(
                s in k.upper()
                for s in ("API_KEY", "AUTH_TOKEN", "OPENAI_BASE_URL", "ANTHROPIC_BASE_URL")
            )
        }
        self.log = raw.open("w", encoding="utf-8")
        self.err = raw.with_suffix(".stderr.txt").open("w", encoding="utf-8")
        self.process = subprocess.Popen(  # noqa: S603 - installed CLI; no source-controlled commands
            args,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.err,
            text=True,
            encoding="utf-8",
        )
        self.events: queue.Queue = queue.Queue()
        self.serial = 0
        self.deadline = time.monotonic() + 60

        def reader():
            for line in self.process.stdout:
                self.events.put(json.loads(line))
            self.events.put({"transportClosed": True})

        threading.Thread(target=reader, daemon=True).start()
        self.call(
            "initialize",
            {
                "clientInfo": {"name": "physrag_benchmark", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        self.send({"method": "initialized", "params": {}})

    def send(self, message):
        self.log.write(json.dumps({"direction": "client", "message": message}) + "\n")
        self.log.flush()
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def receive(self):
        message = self.events.get(timeout=max(0.01, self.deadline - time.monotonic()))
        # account/read includes private email/account routing: retain only auth type/plan.
        saved = json.loads(json.dumps(message))
        if isinstance(saved.get("result"), dict) and "account" in saved["result"]:
            account = saved["result"].get("account") or {}
            saved["result"] = {"account": {k: account.get(k) for k in ("type", "planType")}}
        if isinstance(saved.get("result"), dict):
            saved["result"].pop("accountId", None)
        self.log.write(json.dumps({"direction": "server", "message": saved}) + "\n")
        self.log.flush()
        if message.get("transportClosed"):
            raise RuntimeError("Codex transport closed")
        return message

    def call(self, method, params):
        self.serial += 1
        request_id = self.serial
        self.send({"id": request_id, "method": method, "params": params})
        while True:
            message = self.receive()
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError(str(message["error"]))
                return message["result"]

    def preflight(self):
        account = self.call("account/read", {}).get("account") or {}
        if account.get("type") != "chatgpt":
            raise RuntimeError("STOP: subscription authentication is required")
        limits = self.call("account/rateLimits/read", {})
        limits.pop("accountId", None)
        rate = limits.get("rateLimits") or {}
        credits = rate.get("credits") or {}
        # With funded credits, automatic overflow cannot be ruled out: fail closed.
        if (
            credits.get("hasCredits")
            or credits.get("unlimited")
            or limits.get("ordinaryUsageAllowed") is not True
        ):
            raise RuntimeError("STOP: allowance unavailable or credit overflow is possible")
        if rate.get("spendControlReached") or any(
            (rate.get(w) or {}).get("usedPercent", 0) >= 100 for w in ("primary", "secondary")
        ):
            raise RuntimeError("STOP: subscription allowance exhausted")
        return {
            "authentication": "chatgpt",
            "plan": account.get("planType"),
            "limits": limits,
            "models": self.call("model/list", {}),
        }

    def run(self, task, arm, tools, instructions, settings):
        start = time.monotonic()
        self.deadline = start + settings["max_seconds"]
        schemas = [
            {
                "type": "function",
                "name": s["name"],
                "description": s["description"],
                "inputSchema": s["input_schema"],
            }
            for s, _ in tools
        ]
        functions = {s["name"]: (s, fn) for s, fn in tools}
        record: dict[str, Any] = {
            "task": task.id,
            "arm": arm,
            "success": False,
            "answer": None,
            "tool_calls": 0,
            "tool_response_bytes": 0,
            "source_files_inspected": [],
            "usage": None,
            "error": None,
            "tool_trace": [],
            "model": settings["model"],
            "reasoning": settings["effort"],
        }
        try:
            result = self.call(
                "thread/start",
                {
                    "model": settings["model"],
                    "modelProvider": "openai",
                    "allowProviderModelFallback": False,
                    "ephemeral": True,
                    "cwd": str(settings["empty_cwd"]),
                    "environments": [],
                    "approvalPolicy": "never",
                    "sandbox": "read-only",
                    "baseInstructions": instructions,
                    "developerInstructions": "",
                    "dynamicTools": schemas,
                    "config": {
                        "model_reasoning_effort": settings["effort"],
                        "model_reasoning_summary": "none",
                        "web_search": "disabled",
                    },
                },
            )
            record["session"] = {
                k: result.get(k)
                for k in (
                    "model",
                    "modelProvider",
                    "reasoningEffort",
                    "instructionSources",
                    "serviceTier",
                )
            }
            if (
                result["model"] != settings["model"]
                or result.get("reasoningEffort") != settings["effort"]
            ):
                raise RuntimeError("Model/reasoning configuration mismatch")
            if result.get("instructionSources"):
                raise RuntimeError("Unexpected inherited instruction sources")
            if result["thread"].get("environments"):
                raise RuntimeError("Unexpected environment access")
            thread_id = result["thread"]["id"]
            record["thread_id"] = thread_id
            self.call(
                "turn/start",
                {
                    "threadId": thread_id,
                    "model": settings["model"],
                    "effort": settings["effort"],
                    "summary": "none",
                    "environments": [],
                    "input": [{"type": "text", "text": task.prompt}],
                },
            )
            while True:
                message = self.receive()
                method = message.get("method", "")
                params = message.get("params", {})
                if method == "item/tool/call":
                    import jsonschema

                    name, arguments = params["tool"], params["arguments"]
                    if name not in functions:
                        raise RuntimeError("Isolation violation: unexpected tool " + name)
                    record["tool_calls"] += 1
                    if record["tool_calls"] > settings["max_tool_calls"]:
                        raise RuntimeError("Tool-call budget exhausted")
                    schema, function = functions[name]
                    try:
                        jsonschema.validate(arguments, schema["input_schema"])
                        text = function(arguments)
                    except Exception as error:  # noqa: BLE001 - tool failures are returned to the agent
                        text = f"error: {error}"
                    remaining = settings["max_tool_bytes"] - record["tool_response_bytes"]
                    encoded = text.encode("utf-8")[: max(0, remaining)]
                    text = encoded.decode("utf-8", errors="ignore")
                    size = len(text.encode("utf-8"))
                    record["tool_response_bytes"] += size
                    record["tool_trace"].append({"name": name, "input": arguments, "bytes": size})
                    if name == "read" and not text.startswith("error:"):
                        record["source_files_inspected"].append(arguments["path"])
                    self.send(
                        {
                            "id": message["id"],
                            "result": {
                                "contentItems": [{"type": "inputText", "text": text}],
                                "success": True,
                            },
                        }
                    )
                    if remaining <= 0:
                        raise RuntimeError("Tool-response byte budget exhausted")
                elif "id" in message and "method" in message:
                    raise RuntimeError("Isolation violation: unexpected server request " + method)
                elif method == "thread/tokenUsage/updated":
                    record["usage"] = params["tokenUsage"]["total"]
                elif method == "item/completed":
                    item = params.get("item", {})
                    if item.get("type") == "agentMessage":
                        record["final_text"] = item.get("text", "")
                    if item.get("type") in (
                        "commandExecution",
                        "mcpToolCall",
                        "webSearch",
                        "fileChange",
                    ):
                        raise RuntimeError("Isolation violation: forbidden item " + item["type"])
                elif method == "turn/completed":
                    record["turn_status"] = params["turn"]["status"]
                    if record["turn_status"] != "completed":
                        record["error"] = str(params["turn"].get("error"))
                    break
                elif method == "error":
                    record["error"] = str(params)
                elif method == "warning" and "unavailable" in params.get("message", "").lower():
                    raise RuntimeError(params["message"])
        except Exception as error:  # noqa: BLE001 - preserve failed-session expenditure
            record["error"] = f"{type(error).__name__}: {error}"
        finally:
            record["wall_seconds"] = time.monotonic() - start
            record["source_files_inspected"] = sorted(set(record["source_files_inspected"]))
            record["telemetry_complete"] = record.get("turn_status") == "completed"
        return record

    def close(self):
        self.process.terminate()
        self.process.wait(timeout=10)
        self.log.close()
        self.err.close()
