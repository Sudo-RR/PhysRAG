"""A Model Context Protocol server for tools, over stdio, with the standard library.

MCP's stdio transport carries JSON-RPC 2.0 messages, one per line, in UTF-8. This server
answers ``initialize``, ``ping``, ``tools/list`` and ``tools/call``. It ignores
notifications and responses, and answers anything else with a JSON-RPC error. It writes
nothing to its output but messages, so it can run under any MCP client.

Only this small part of the protocol is implemented, on purpose: one tool needs no more,
and it adds no dependency (ADR 0005, decision 5).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import IO, Any, Final

PROTOCOL_VERSIONS: Final = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
"""Versions this server speaks, newest first. Their tools subset is the same."""
MAX_MESSAGE_BYTES: Final = 1024 * 1024

PARSE_ERROR: Final = -32700
INVALID_REQUEST: Final = -32600
METHOD_NOT_FOUND: Final = -32601
INVALID_PARAMS: Final = -32602
INTERNAL_ERROR: Final = -32603

type Message = dict[str, Any]


class ToolFailed(Exception):
    """The tool could not answer. Its message goes back to the caller as a tool error, so
    an agent can read it and try again."""


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    call: Callable[[Mapping[str, Any]], str]
    """Answer the arguments with text, or raise :class:`ToolFailed`."""


def _error(identifier: object, code: int, message: str) -> Message:
    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": code, "message": message}}


def _result(identifier: object, result: Mapping[str, Any]) -> Message:
    return {"jsonrpc": "2.0", "id": identifier, "result": result}


class Server:
    """Serve ``tools`` to one client."""

    def __init__(self, tools: Sequence[Tool], *, name: str, version: str) -> None:
        self.tools = {tool.name: tool for tool in tools}
        self.info = {"name": name, "version": version}

    def handle(self, message: object) -> Message | None:
        """The reply to one decoded message, or None for a notification or a response."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "expected a JSON-RPC 2.0 message object")
        if "method" not in message:
            if "result" in message or "error" in message:
                return None  # a response to a request this server never sends
            return _error(None, INVALID_REQUEST, "a message needs a method")
        method = message["method"]
        if "id" not in message:
            return None  # notifications, such as notifications/initialized, need no reply
        identifier = message["id"]
        if isinstance(identifier, bool) or not isinstance(identifier, str | int):
            return _error(None, INVALID_REQUEST, "id must be a string or an integer")
        if not isinstance(method, str):
            return _error(identifier, INVALID_REQUEST, "method must be a string")
        params = message.get("params", {})
        if not isinstance(params, dict):
            return _error(identifier, INVALID_PARAMS, "params must be an object")
        if method == "initialize":
            return _result(identifier, self._initialize(params))
        if method == "ping":
            return _result(identifier, {})
        if method == "tools/list":
            return _result(identifier, {"tools": [self._describe(t) for t in self.tools.values()]})
        if method == "tools/call":
            return self._call(identifier, params)
        return _error(identifier, METHOD_NOT_FOUND, f"unknown method {method[:100]!r}")

    def _initialize(self, params: Mapping[str, Any]) -> Message:
        asked = params.get("protocolVersion")
        version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": self.info,
        }

    @staticmethod
    def _describe(tool: Tool) -> Message:
        return {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.input_schema,
        }

    def _call(self, identifier: object, params: Mapping[str, Any]) -> Message:
        name = params.get("name")
        tool = self.tools.get(name) if isinstance(name, str) else None
        if tool is None:
            return _error(identifier, INVALID_PARAMS, f"unknown tool {str(name)[:100]!r}")
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict):
            return _error(identifier, INVALID_PARAMS, "arguments must be an object")
        try:
            text, failed = tool.call(arguments), False
        except ToolFailed as error:
            text, failed = str(error), True
        except Exception as error:  # noqa: BLE001 - one failed call must not stop the server
            return _error(identifier, INTERNAL_ERROR, f"the tool failed: {type(error).__name__}")
        return _result(identifier, {"content": [{"type": "text", "text": text}], "isError": failed})

    def handle_line(self, line: bytes) -> Message | None:
        """The reply to one line of input."""
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _error(None, PARSE_ERROR, "not a JSON message in UTF-8")
        return self.handle(message)

    def serve(self, reader: IO[bytes], writer: IO[bytes]) -> None:
        """Answer messages from ``reader`` on ``writer`` until ``reader`` ends."""
        while line := reader.readline(MAX_MESSAGE_BYTES + 1):
            reply: Message | None
            if len(line) > MAX_MESSAGE_BYTES and not line.endswith(b"\n"):
                while (rest := reader.readline(MAX_MESSAGE_BYTES)) and not rest.endswith(b"\n"):
                    pass
                reply = _error(None, INVALID_REQUEST, f"a message over {MAX_MESSAGE_BYTES} bytes")
            elif line.strip():
                reply = self.handle_line(line)
            else:
                continue
            if reply is not None:
                text = json.dumps(reply, ensure_ascii=False, separators=(",", ":"))
                writer.write(text.encode("utf-8") + b"\n")
                writer.flush()
