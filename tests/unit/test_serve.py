"""physrag serve: the lookup over HTTP, on a real socket on this machine."""

from __future__ import annotations

import http.client
import io
import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from physrag.api import cli
from physrag.api.cli import build_parser, main, serve_command
from physrag.dense.store import IndexStore
from physrag.lookup.service import LookupService
from physrag.web import server as web_server
from physrag.web.server import MAX_BODY_BYTES, LookupServer
from support.lookup import Models, World, live_store, make_world, service_for

LOCAL = "127.0.0.1"


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("serve"))


@pytest.fixture
def models(world: World, monkeypatch: pytest.MonkeyPatch) -> Models:
    return Models(world, monkeypatch)


@pytest.fixture
def store(world: World, tmp_path: Path) -> IndexStore:
    return live_store(world, tmp_path / "store")


@dataclass
class Served:
    server: LookupServer
    store: IndexStore

    @property
    def port(self) -> int:
        return self.server.server_port


@pytest.fixture
def served(world: World, models: Models, store: IndexStore) -> Iterator[Served]:
    assert models.loaded == []
    server = LookupServer((LOCAL, 0), service_for(world, store.root))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Served(server, store)
    server.shutdown()
    server.server_close()
    thread.join()


@dataclass
class Reply:
    status: int
    headers: http.client.HTTPMessage
    document: Any


def request(
    port: int,
    method: str,
    path: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Reply:
    connection = http.client.HTTPConnection(LOCAL, port, timeout=30)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return Reply(response.status, response.headers, json.loads(response.read()))
    finally:
        connection.close()


def lookup(port: int, **arguments: Any) -> Reply:
    body = json.dumps(arguments).encode()
    return request(port, "POST", "/lookup", body, {"Content-Type": "application/json"})


def raw(port: int, data: bytes, *, end_writes: bool = False) -> bytes:
    """Send ``data`` as it is, and read the whole reply."""
    with socket.create_connection((LOCAL, port), timeout=30) as connection:
        connection.sendall(data)
        if end_writes:
            connection.shutdown(socket.SHUT_WR)
        chunks = []
        while chunk := connection.recv(65536):
            chunks.append(chunk)
    return b"".join(chunks)


def test_health_describes_the_order_and_the_live_index(served: Served) -> None:
    reply = request(served.port, "GET", "/health?anything=ignored")
    assert reply.status == 200
    document = reply.document
    assert (document["status"], document["mathematics_first"], document["per_library"]) == (
        "ok",
        "second",
        2,
    )
    assert [library["id"] for library in document["libraries"]] == ["example", "second"]
    assert (document["index"]["count"], document["index"]["sample"]) == (5, None)


def test_a_lookup_answers_as_physrag_lookup_json_does(served: Served, models: Models) -> None:
    exact = lookup(served.port, query="Mechanics.boost")
    assert exact.status == 200
    assert (exact.document["kind"], exact.document["mode"]) == ("lookup", "exact")
    hits = [hit for group in exact.document["groups"] for hit in group["hits"]]
    assert [(hit["name"], hit["path"], hit["line"]) for hit in hits] == [
        ("Mechanics.boost", "Example/Mechanics.lean", 10)
    ]
    assert models.loaded == []
    words = lookup(served.port, query="inner product", maths=True, per_library=1.0)
    assert words.document["mode"] == "words"
    assert [group["library"] for group in words.document["groups"]] == ["second", "example"]
    assert words.document["per_library"] == 1
    assert models.loaded == [64]
    assert words.headers["Content-Type"] == "application/json; charset=utf-8"
    assert (words.headers["Cache-Control"], words.headers["X-Content-Type-Options"]) == (
        "no-store",
        "nosniff",
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"{}", "arguments: 'query' is a required property"),
        (b"[]", "arguments: [] is not of type 'object'"),
        (b'{"query": "x", "per_library": 0}', "per_library: 0 is less than the minimum of 1"),
        (b'{"query": "x", "extra": 1}', "Additional properties are not allowed"),
        (b'{"query": "   "}', "the query is empty"),
        (b"{not json", "the body is not JSON in UTF-8"),
        (b'{"query": "\xff"}', "the body is not JSON in UTF-8"),
        (b"[" * 5000, "the body is not JSON in UTF-8"),
    ],
)
def test_bad_requests_are_refused_with_a_reason(served: Served, body: bytes, message: str) -> None:
    reply = request(served.port, "POST", "/lookup", body, {"Content-Type": "application/json"})
    assert reply.status == 400
    assert message in reply.document["error"]


def test_only_json_of_a_known_size_is_read(served: Served) -> None:
    plain = request(served.port, "POST", "/lookup", b"{}", {"Content-Type": "text/plain"})
    assert (plain.status, plain.document["error"]) == (
        415,
        "send the arguments as application/json",
    )
    head = b"POST /lookup HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
    chunked = raw(served.port, head + b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
    assert chunked.startswith(b"HTTP/1.0 411 ")
    unknown = raw(served.port, head + b"\r\n")
    assert unknown.startswith(b"HTTP/1.0 411 ")
    for length, status in [
        (b"ten", b"400"),
        (b"-1", b"400"),
        (b"%d" % (MAX_BODY_BYTES + 1), b"413"),
    ]:
        reply = raw(served.port, head + b"Content-Length: " + length + b"\r\n\r\n")
        assert reply.startswith(b"HTTP/1.0 " + status + b" "), reply
    short = raw(served.port, head + b"Content-Length: 10\r\n\r\n{}", end_writes=True)
    assert short.startswith(b"HTTP/1.0 400 ")
    assert b"the body ended before its Content-Length" in short


def test_only_two_paths_answer(served: Served) -> None:
    missing = request(served.port, "GET", "/nowhere")
    assert (missing.status, missing.document["error"]) == (404, "use POST /lookup or GET /health")
    assert request(served.port, "POST", "/nowhere", b"{}").status == 404
    get_lookup = request(served.port, "GET", "/lookup")
    assert (get_lookup.status, get_lookup.headers["Allow"]) == (405, "POST")
    post_health = request(served.port, "POST", "/health", b"{}")
    assert (post_health.status, post_health.headers["Allow"]) == (405, "GET")


def test_an_unreadable_index_is_unavailable_until_mended(served: Served) -> None:
    pointer = served.store.root / "current.json"
    good = pointer.read_bytes()
    pointer.write_text("{", encoding="utf-8")
    health = request(served.port, "GET", "/health")
    assert (health.status, health.document["status"]) == (503, "unavailable")
    assert "current.json is not readable" in health.document["error"]
    refused = lookup(served.port, query="Mechanics.boost")
    assert (refused.status, "current.json is not readable" in refused.document["error"]) == (
        503,
        True,
    )
    pointer.write_bytes(good)
    assert lookup(served.port, query="Mechanics.boost").status == 200


def test_a_failing_lookup_does_not_stop_the_server_or_leak_its_message(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object, **__: object) -> dict[str, Any]:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(LookupService, "answer", broken)
    reply = lookup(served.port, query="Mechanics.boost")
    assert (reply.status, reply.document) == (500, {"error": "the lookup failed: RuntimeError"})
    monkeypatch.undo()
    assert lookup(served.port, query="Mechanics.boost").status == 200


def test_serving_logs_nothing_about_requests(
    served: Served, capsys: pytest.CaptureFixture[str]
) -> None:
    lookup(served.port, query="Mechanics.boost")
    lookup(served.port, query="   ")
    request(served.port, "GET", "/health")
    request(served.port, "GET", "/nowhere?query=Mechanics.boost")
    assert capsys.readouterr() == ("", "")


def test_a_broken_connection_is_reported_in_one_line(
    served: Served, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        raise ConnectionResetError("a request body would never appear here")
    except ConnectionResetError:
        served.server.handle_error(None, (LOCAL, 1))
    assert capsys.readouterr().err == "physrag serve: a connection failed: ConnectionResetError\n"


def read_to_end(connection: socket.socket) -> bytes:
    chunks = []
    while chunk := connection.recv(65536):
        chunks.append(chunk)
    return b"".join(chunks)


def test_closing_waits_briefly_for_what_the_client_still_sends(
    served: Served, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = b"POST /lookup HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
    # Refused before its body is read, the client sends the body anyway: the reply survives.
    with socket.create_connection((LOCAL, served.port), timeout=30) as connection:
        connection.sendall(head + b"Content-Length: %d\r\n\r\n" % (MAX_BODY_BYTES + 1))
        reply = read_to_end(connection)
        connection.sendall(b"x" * (MAX_BODY_BYTES + 1))
    assert reply.startswith(b"HTTP/1.0 413 ")
    # A client that neither sends nor closes is waited for only so long.
    monkeypatch.setattr(web_server, "LINGER_SECONDS", 0.2)
    with socket.create_connection((LOCAL, served.port), timeout=30) as connection:
        connection.sendall(b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n")
        assert read_to_end(connection).startswith(b"HTTP/1.0 200 ")
        time.sleep(0.6)
    # With no time to wait, the connection closes at once.
    monkeypatch.setattr(web_server, "LINGER_SECONDS", 0)
    assert request(served.port, "GET", "/health").status == 200


# --- physrag serve ------------------------------------------------------------------------


def run_serve(world: World, index: Path, *extra: str) -> tuple[int, str, str]:
    argv = ["serve", "--index", str(index), "--config", str(world.config)]
    args = build_parser().parse_args([*argv, "--order", str(world.order), *extra])
    out, err = io.StringIO(), io.StringIO()
    code = serve_command(args, out, err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.usefixtures("models")
def test_physrag_serve_listens_until_interrupted(
    world: World, store: IndexStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ports: list[int] = []

    def interrupted(self: LookupServer, *_: object) -> None:
        ports.append(self.server_port)
        raise KeyboardInterrupt

    monkeypatch.setattr(LookupServer, "serve_forever", interrupted)
    code, out, err = run_serve(world, store.root, "--port", "0")
    assert (code, err) == (0, "")
    assert out == (
        f"Serving the lookup: POST http://127.0.0.1:{ports[0]}/lookup, "
        f"GET http://127.0.0.1:{ports[0]}/health. Stop with Ctrl+C.\n"
    )


@pytest.mark.usefixtures("models")
def test_physrag_serve_warns_when_other_machines_can_reach_it(
    world: World, store: IndexStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(LookupServer, "serve_forever", lambda *_: None)
    monkeypatch.setattr(cli, "_loopback", lambda _: False)
    code, _, err = run_serve(world, store.root, "--port", "0")
    assert code == 0
    assert err == (
        "warning: 127.0.0.1 can be reached from other machines, and physrag serve has no "
        "sign-in or rate limits\n"
    )


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("127.0.0.1", True),
        ("127.8.9.10", True),
        ("localhost", True),
        ("::1", True),
        ("192.0.2.7", False),
        ("example.org", False),
    ],
)
def test_loopback_hosts(host: str, loopback: bool) -> None:
    assert cli._loopback(host) is loopback


@pytest.mark.usefixtures("models")
def test_physrag_serve_reports_a_port_in_use(world: World, store: IndexStore) -> None:
    with socket.socket() as taken:
        taken.bind((LOCAL, 0))
        taken.listen()
        port = taken.getsockname()[1]
        code, out, err = run_serve(world, store.root, "--port", str(port))
    assert (code, out) == (1, "")
    assert err.startswith(f"error: cannot listen on 127.0.0.1 port {port}: ")


@pytest.mark.usefixtures("models")
def test_physrag_serve_reports_problems_on_standard_error(world: World, tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    code, out, err = run_serve(world, missing)
    assert (code, out) == (1, "")
    assert err.startswith(f"error: {missing.as_posix()} is not a readable index")
    code, _, err = run_serve(world, world.index, "--config", str(tmp_path / "none.yaml"))
    assert (code, err.splitlines()[0]) == (1, f"{(tmp_path / 'none.yaml').as_posix()}: invalid")


@pytest.mark.parametrize("port", ["-1", "65536", "http"])
def test_ports_out_of_range_are_refused(port: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        build_parser().parse_args(["serve", "--index", "x", "--port", port])
    assert stopped.value.code == 2
    assert "--port" in capsys.readouterr().err


@pytest.mark.usefixtures("models")
def test_main_runs_physrag_serve(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["serve", "--index", str(tmp_path / "missing"), "--config", str(world.config)]
    assert main([*argv, "--order", str(world.order)]) == 1
    captured = capsys.readouterr()
    assert (captured.out, captured.err.startswith("error: ")) == ("", True)


def test_physrag_serve_needs_the_dense_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "physrag.lookup.service", None)
    assert main(["serve", "--index", "x"]) == 2
    assert capsys.readouterr().err == (
        "physrag serve needs the dense extra; physrag.lookup.service is missing. "
        "Install it with: uv sync --extra dense\n"
    )


def test_the_server_reads_with_a_time_limit() -> None:
    assert web_server.LookupHandler.timeout == web_server.READ_TIMEOUT_SECONDS == 30
