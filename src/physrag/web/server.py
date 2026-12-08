"""The lookup over HTTP, written with the standard library.

- ``POST /lookup`` takes the lookup's arguments as a JSON object, as the MCP tool does, and
  returns the answer of ``physrag lookup --json``.
- ``GET /health`` describes the live index, or says why it cannot be read.

Queries travel in request bodies, never in URLs, and nothing about a request is logged.
Imported only when ``physrag serve`` runs, since the lookup needs the ``dense`` extra.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final

from physrag import __version__
from physrag.lookup.arguments import Arguments, ArgumentsInvalid
from physrag.lookup.engine import QueryInvalid
from physrag.lookup.service import UNAVAILABLE, LookupService

MAX_BODY_BYTES: Final = 64 * 1024
READ_TIMEOUT_SECONDS: Final = 30
LINGER_SECONDS = 2.0
"""How long a closing connection waits for the client to finish sending."""


class _Refused(Exception):
    """A request refused before the lookup runs."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status


class LookupServer(ThreadingHTTPServer):
    """Answers lookups from ``service``. Requests are read in parallel, and answered one at
    a time, since the service keeps one index and one model."""

    daemon_threads = True
    # On Windows, SO_REUSEADDR would let another program bind the same port.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, address: tuple[str, int], service: LookupService) -> None:
        super().__init__(address, LookupHandler)
        self.service = service
        self.arguments = Arguments(service.order)
        self.lock = threading.Lock()

    def handle_error(self, request: Any, client_address: Any) -> None:  # noqa: ARG002
        """Report a broken connection in one line, without a traceback or the request."""
        error = sys.exc_info()[1]
        sys.stderr.write(f"physrag serve: a connection failed: {type(error).__name__}\n")

    def shutdown_request(self, request: Any) -> None:
        """Close gently: stop writing, then read and drop what the client still sends, for
        at most ``LINGER_SECONDS``. Closing with input unread resets the connection, which
        can destroy a reply the client has not read yet, such as a refusal sent before the
        request's body was read."""
        deadline = time.monotonic() + LINGER_SECONDS
        try:
            request.shutdown(socket.SHUT_WR)
            while (left := deadline - time.monotonic()) > 0:
                request.settimeout(left)
                if not request.recv(65536):
                    break
        except OSError:
            pass  # the client went, or stayed silent too long: close regardless
        self.close_request(request)


class LookupHandler(BaseHTTPRequestHandler):
    """One request."""

    server: LookupServer
    server_version = "physrag"
    sys_version = ""
    timeout = READ_TIMEOUT_SECONDS

    def log_message(self, format: str, *args: Any) -> None:
        """Log nothing: a request's path or body could reveal a query (threat T19)."""

    def do_GET(self) -> None:
        path = self._path()
        if path == "/health":
            self._health()
        elif path == "/lookup":
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "use POST"}, allow="POST")
        else:
            self._not_found()

    def do_POST(self) -> None:
        path = self._path()
        if path == "/lookup":
            self._lookup()
        elif path == "/health":
            self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "use GET"}, allow="GET")
        else:
            self._not_found()

    def _path(self) -> str:
        return self.path.split("?", 1)[0]

    def _not_found(self) -> None:
        self._send(HTTPStatus.NOT_FOUND, {"error": "use POST /lookup or GET /health"})

    def _health(self) -> None:
        server = self.server
        try:
            with server.lock:
                index = server.service.status()
        except UNAVAILABLE as error:
            self._send(
                HTTPStatus.SERVICE_UNAVAILABLE, {"status": "unavailable", "error": str(error)}
            )
            return
        order = server.service.order
        self._send(
            HTTPStatus.OK,
            {
                "status": "ok",
                "version": __version__,
                "libraries": [{"id": lib.id, "name": lib.name} for lib in order.libraries],
                "mathematics_first": order.mathematics_first,
                "per_library": order.per_library,
                "index": index,
            },
        )

    def _lookup(self) -> None:
        server = self.server
        try:
            asked = server.arguments.parse(self._body())
            with server.lock:
                answer = server.service.answer(
                    asked.query, mathematics=asked.mathematics, per_library=asked.per_library
                )
        except _Refused as refused:
            self.close_connection = True  # the body may be unread
            self._send(refused.status, {"error": str(refused)})
        except (ArgumentsInvalid, QueryInvalid) as invalid:
            self._send(HTTPStatus.BAD_REQUEST, {"error": str(invalid)})
        except UNAVAILABLE as error:
            self._send(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)})
        except Exception as error:  # noqa: BLE001 - answered without its message; serving goes on
            failed = f"the lookup failed: {type(error).__name__}"
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": failed})
        else:
            self._send(HTTPStatus.OK, answer)

    def _body(self) -> object:
        """The request's JSON body, read only if it is JSON of an allowed size."""
        media_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise _Refused(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send the arguments as application/json"
            )
        length_text = self.headers.get("Content-Length")
        if length_text is None or "Transfer-Encoding" in self.headers:
            raise _Refused(HTTPStatus.LENGTH_REQUIRED, "send a Content-Length, not chunks")
        try:
            length = int(length_text)
        except ValueError:
            raise _Refused(HTTPStatus.BAD_REQUEST, "the Content-Length is not a number") from None
        if length < 0:
            raise _Refused(HTTPStatus.BAD_REQUEST, "the Content-Length is negative")
        if length > MAX_BODY_BYTES:
            too_large = f"the body is over {MAX_BODY_BYTES} bytes"
            raise _Refused(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, too_large)
        body = self.rfile.read(length)
        if len(body) != length:
            raise _Refused(HTTPStatus.BAD_REQUEST, "the body ended before its Content-Length")
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise _Refused(HTTPStatus.BAD_REQUEST, "the body is not JSON in UTF-8") from None

    def _send(self, status: HTTPStatus, document: Any, *, allow: str | None = None) -> None:
        body = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if allow is not None:
            self.send_header("Allow", allow)
        self.end_headers()
        self.wfile.write(body)
