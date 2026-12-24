"""HTTP API: python -m evalsuite serve. Standard library only, localhost by default.

GET  /health    {"status": "ok", "checks": ["C1", ..., "C11"]}
POST /evaluate  body: one case object, or {"cases": [case, ...]}; returns the report data
POST /compare   body: {"cases": [case, ...], "base": "v1", "new": "v2"}; returns the comparison

Cases must carry an inline "inventory": the server never reads a file a request names.
There is no authentication, so it binds to 127.0.0.1 unless told otherwise.
The model judge is not offered here: it costs money and is slow.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import api
from .checks import REGISTRY
from .models import InputError

MAX_BODY = 1_000_000  # bytes


class Handler(BaseHTTPRequestHandler):
    server_version = "evalsuite"

    def log_message(self, fmt, *args):  # quiet unless the server was started verbose
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _send(self, status, payload):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            ids = sorted(REGISTRY, key=lambda k: int(k[1:]))
            return self._send(200, {"status": "ok", "checks": ids})
        self._send(404, {"error": f"no route GET {self.path}"})

    def do_POST(self):
        routes = {"/evaluate": _evaluate, "/compare": _compare}
        if self.path not in routes:
            return self._send(404, {"error": f"no route POST {self.path}"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._send(400, {"error": "bad Content-Length"})
        if length < 0:
            return self._send(400, {"error": "bad Content-Length"})
        if length > getattr(self.server, "max_body", MAX_BODY):
            self.close_connection = True  # the unread body must not be parsed as a request
            return self._send(413, {"error": "request body too large"})
        try:
            payload = json.loads(self.rfile.read(length) or b"null")
            return self._send(200, routes[self.path](payload))
        except json.JSONDecodeError as error:
            return self._send(400, {"error": f"body is not JSON: {error}"})
        except ValueError as error:  # InputError, and compare's "no shared case"
            return self._send(400, {"error": str(error)})


def _cases(payload):
    if isinstance(payload, dict) and "cases" in payload:
        return api.parse_cases(payload["cases"])
    if isinstance(payload, dict):
        return api.parse_cases([payload])
    raise InputError("give one case object, or {\"cases\": [...]}")


def _evaluate(payload):
    return api.evaluate_cases(_cases(payload))


def _compare(payload):
    if not isinstance(payload, dict) or not {"base", "new"} <= set(payload):
        raise InputError("give {\"cases\": [...], \"base\": ..., \"new\": ...}")
    return api.compare_cases(_cases(payload), payload["base"], payload["new"])


def make_server(host="127.0.0.1", port=8000, verbose=False):
    server = ThreadingHTTPServer((host, port), Handler)
    server.verbose = verbose
    return server


def serve(host="127.0.0.1", port=8000):
    server = make_server(host, port, verbose=True)
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"warning: listening on {host} with no authentication")
    print(f"evalsuite API on http://{host}:{server.server_address[1]} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
