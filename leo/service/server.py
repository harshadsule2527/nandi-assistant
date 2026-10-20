"""Minimal HTTP service exposing the orchestrator (stdlib http.server).

Endpoints:
    GET  /health            -> {"status": "ok", "backend": "..."}
    POST /chat {message, session?}  -> {"reply": "..."}

Phase 1 is non-streaming over HTTP for simplicity; the in-process text client
streams. Streaming over HTTP (SSE/websocket) is a later refinement.
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..logging_setup import get_logger
from ..orchestrator import Orchestrator

log = get_logger("leo.service")


def _make_handler(orch: Orchestrator):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                self._send(200, {"status": "ok", "backend": orch.backend.name})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if self.path != "/chat":
                self._send(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(length) or b"{}")
                message = str(data.get("message", "")).strip()
                session = str(data.get("session") or orch.config.get(
                    "app", "default_session", default="default"))
                if not message:
                    self._send(400, {"error": "missing 'message'"})
                    return
                reply = orch.handle(message, session)
                self._send(200, {"reply": reply, "session": session})
            except Exception as exc:  # noqa: BLE001
                log.exception("chat request failed")
                self._send(500, {"error": str(exc)})

        def log_message(self, *args):  # silence default stderr logging
            return

    return Handler


def serve(orch: Orchestrator, host: str = "127.0.0.1", port: int = 8765) -> None:
    server = ThreadingHTTPServer((host, port), _make_handler(orch))
    log.info("Leo service listening on http://%s:%d (backend=%s)", host, port, orch.backend.name)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
        server.shutdown()
