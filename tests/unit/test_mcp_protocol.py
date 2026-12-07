from __future__ import annotations

import io
import json
from collections.abc import Mapping
from typing import Any

import pytest

from physrag.mcp import protocol
from physrag.mcp.protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    PROTOCOL_VERSIONS,
    Server,
    Tool,
    ToolFailed,
)

SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}}


def echo(arguments: Mapping[str, Any]) -> str:
    if arguments.get("text") == "fail":
        raise ToolFailed("asked to fail")
    if arguments.get("text") == "crash":
        raise RuntimeError("a bug, with C:/private/path in its message")
    return f"echo: {arguments.get('text')}"


@pytest.fixture
def server() -> Server:
    return Server([Tool("echo", "Say it back.", SCHEMA, echo)], name="test", version="1.0")


def request(method: object, params: object = None, identifier: object = 1) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": identifier, "method": method}
    if params is not None:
        message["params"] = params
    return message


def error_of(reply: dict[str, Any] | None) -> tuple[object, int]:
    assert reply is not None
    return reply["id"], reply["error"]["code"]


@pytest.mark.parametrize(
    ("asked", "given"),
    [
        ("2025-06-18", "2025-06-18"),
        ("2024-11-05", "2024-11-05"),
        ("1999-01-01", PROTOCOL_VERSIONS[0]),
        (None, PROTOCOL_VERSIONS[0]),
    ],
)
def test_initialize_agrees_a_version_and_offers_tools(
    server: Server, asked: str | None, given: str
) -> None:
    params: dict[str, Any] = {"capabilities": {}, "clientInfo": {"name": "client", "version": "0"}}
    if asked is not None:
        params["protocolVersion"] = asked
    assert server.handle(request("initialize", params)) == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "protocolVersion": given,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "test", "version": "1.0"},
        },
    }


def test_tools_are_listed_and_called(server: Server) -> None:
    assert server.handle(request("tools/list", identifier="list")) == {
        "jsonrpc": "2.0",
        "id": "list",
        "result": {
            "tools": [{"name": "echo", "description": "Say it back.", "inputSchema": SCHEMA}]
        },
    }
    call = request("tools/call", {"name": "echo", "arguments": {"text": "hello"}}, 7)
    assert server.handle(call) == {
        "jsonrpc": "2.0",
        "id": 7,
        "result": {"content": [{"type": "text", "text": "echo: hello"}], "isError": False},
    }
    # Arguments may be left out.
    reply = server.handle(request("tools/call", {"name": "echo"}))
    assert reply is not None
    assert reply["result"]["content"][0]["text"] == "echo: None"
    assert server.handle(request("ping")) == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_a_tool_that_cannot_answer_says_why(server: Server) -> None:
    reply = server.handle(request("tools/call", {"name": "echo", "arguments": {"text": "fail"}}))
    assert reply is not None
    assert reply["result"] == {
        "content": [{"type": "text", "text": "asked to fail"}],
        "isError": True,
    }


def test_a_failing_tool_does_not_stop_the_server_or_leak_its_message(server: Server) -> None:
    reply = server.handle(request("tools/call", {"name": "echo", "arguments": {"text": "crash"}}))
    assert error_of(reply) == (1, INTERNAL_ERROR)
    assert reply is not None
    assert reply["error"]["message"] == "the tool failed: RuntimeError"
    assert server.handle(request("ping"))


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (request("tools/call", {"name": "nothing"}), (1, INVALID_PARAMS)),
        (request("tools/call", {"name": 3}), (1, INVALID_PARAMS)),
        (request("tools/call", {"name": "echo", "arguments": []}), (1, INVALID_PARAMS)),
        (request("tools/list", []), (1, INVALID_PARAMS)),
        (request("resources/list"), (1, METHOD_NOT_FOUND)),
        (request(3), (1, INVALID_REQUEST)),
        (request("ping", identifier=None), (None, INVALID_REQUEST)),
        (request("ping", identifier=True), (None, INVALID_REQUEST)),
        (request("ping", identifier=1.5), (None, INVALID_REQUEST)),
        ({"jsonrpc": "1.0", "id": 1, "method": "ping"}, (None, INVALID_REQUEST)),
        ({"jsonrpc": "2.0", "id": 1}, (None, INVALID_REQUEST)),
        ([request("ping")], (None, INVALID_REQUEST)),
        ("ping", (None, INVALID_REQUEST)),
    ],
)
def test_bad_requests_get_json_rpc_errors(
    server: Server, message: object, expected: tuple[object, int]
) -> None:
    assert error_of(server.handle(message)) == expected


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
        {"jsonrpc": "2.0", "method": "tools/call"},
        {"jsonrpc": "2.0", "id": 4, "result": {}},
        {"jsonrpc": "2.0", "id": 4, "error": {"code": 1, "message": "no"}},
    ],
)
def test_notifications_and_responses_get_no_reply(server: Server, message: object) -> None:
    assert server.handle(message) is None


def lines(*messages: object) -> bytes:
    return b"".join(
        (m if isinstance(m, bytes) else json.dumps(m).encode()) + b"\n" for m in messages
    )


def serve(server: Server, data: bytes) -> list[dict[str, Any]]:
    out = io.BytesIO()
    server.serve(io.BytesIO(data), out)
    text = out.getvalue().decode("utf-8")
    assert text.endswith("\n") or text == ""
    return [json.loads(line) for line in text.splitlines()]


def test_serve_answers_one_line_per_request_until_the_input_ends(server: Server) -> None:
    data = lines(
        request("initialize", {"protocolVersion": "2025-06-18"}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        b"",
        b"   \r",
        request("tools/call", {"name": "echo", "arguments": {"text": "caf\u00e9 \u2192 ok"}}, 2),
    )
    # A client may end lines with CRLF.
    replies = serve(server, data.replace(b"\n", b"\r\n"))
    assert [reply["id"] for reply in replies] == [1, 2]
    assert replies[1]["result"]["content"][0]["text"] == "echo: caf\u00e9 \u2192 ok"
    assert serve(server, b"") == []


def test_unreadable_lines_are_parse_errors_and_serving_goes_on(server: Server) -> None:
    replies = serve(server, lines(b"{not json", b"\xff\xfe", request("ping", identifier=9)))
    assert [(reply["id"], reply.get("error", {}).get("code")) for reply in replies] == [
        (None, PARSE_ERROR),
        (None, PARSE_ERROR),
        (9, None),
    ]


def test_an_oversized_message_is_refused_and_skipped(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(protocol, "MAX_MESSAGE_BYTES", 64)
    huge = json.dumps(request("tools/call", {"name": "echo", "arguments": {"text": "x" * 300}}))
    replies = serve(server, lines(huge.encode(), request("ping", identifier=2)))
    assert [(reply["id"], reply.get("error", {}).get("code")) for reply in replies] == [
        (None, INVALID_REQUEST),
        (2, None),
    ]
    assert replies[0]["error"]["message"] == "a message over 64 bytes"
    # A message that fills the limit exactly is read whole.
    exact = json.dumps(request("ping", identifier=3)).encode()
    monkeypatch.setattr(protocol, "MAX_MESSAGE_BYTES", len(exact))
    assert serve(server, exact + b"\n")[0]["id"] == 3
    # An oversized last message with no newline is refused too.
    assert serve(server, huge.encode())[0]["error"]["code"] == INVALID_REQUEST
