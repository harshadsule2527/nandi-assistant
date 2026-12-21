"""Minimal HTTP service exposing the orchestrator (stdlib http.server).

Endpoints:
    GET  /health            -> {"status": "ok", "backend": "..."}   (liveness, no token)
    GET  /status            -> latest health report + metrics for the last hour
    POST /chat {message, session?}  -> {"reply": "..."}

/chat can act on the PC and /status describes what Nandi has been doing, so
both are locked down:
  - the caller must send the service token in ``X-Nandi-Token`` (generated on
    first run into ``data/service.token``; clients on this machine read it
    from there, others pass it via the ``NANDI_TOKEN`` environment variable);
  - requests carrying an ``Origin`` header are refused: that is a web page in
    a browser, never a Nandi client;
  - the ``Host`` header must name this machine (blocks DNS rebinding);
  - the body must be ``application/json`` (POST only).

Phase 1 is non-streaming over HTTP for simplicity; the in-process text client
streams. Streaming over HTTP (SSE/websocket) is a later refinement.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ..logging_setup import get_logger
from ..observability import set_attributes, span, telemetry_store
from ..orchestrator import Orchestrator

log = get_logger("nandi.service")

TOKEN_HEADER = "X-Nandi-Token"
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
_ANY_HOSTS = {"0.0.0.0", "::", ""}
_MAX_BODY = 1_000_000


def token_path(config) -> Path:
    db = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
    return Path(db).parent / "service.token"


def load_or_create_token(path: Path) -> str:
    """The service token, generated on first use."""
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    return token


def client_token(config) -> str:
    """Token a client should send: ``NANDI_TOKEN``, else this machine's token file."""
    token = os.environ.get("NANDI_TOKEN", "").strip()
    if token:
        return token
    try:
        return token_path(config).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _hostname(host_header: str) -> str:
    h = host_header.strip().lower()
    if h.startswith("["):
        return h[:h.find("]") + 1]
    return h.split(":", 1)[0]


def _status(monitor) -> dict:
    out: dict = {"health": None, "metrics": []}
    if monitor is not None:
        report = monitor.last_report or monitor.run()
        out["health"] = report.as_dict()
    store = telemetry_store()
    if store is not None:
        out["metrics"] = [
            {"name": s.name, "count": s.count, "errors": s.errors,
             "p50_ms": round(s.p50_ms, 1), "p95_ms": round(s.p95_ms, 1), "max_ms": round(s.max_ms, 1)}
            for s in store.operation_stats(3600)
        ]
    return out


def _make_handler(orch: Orchestrator, token: str, allowed_hosts: set[str] | None = None,
                  monitor=None):
    """``allowed_hosts`` None disables the Host check (bound to all interfaces).
    ``monitor`` (a HealthMonitor) backs ``/status``."""

    class Handler(BaseHTTPRequestHandler):
        timeout = 30  # prevent stalled clients from pinning worker threads forever

        def _send(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refusal(self, needs_body: bool = True) -> tuple[int, str] | None:
            if self.headers.get("Origin") is not None:
                return 403, "requests from web pages are not allowed"
            if allowed_hosts is not None and _hostname(self.headers.get("Host", "")) not in allowed_hosts:
                return 403, "unexpected Host header"
            if needs_body and not self.headers.get("Content-Type", "").lower().startswith("application/json"):
                return 415, "Content-Type must be application/json"
            sent = self.headers.get(TOKEN_HEADER, "")
            if not hmac.compare_digest(sent.encode("utf-8"), token.encode("utf-8")):
                return 401, f"missing or wrong {TOKEN_HEADER}"
            return None

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                self._send(200, {"status": "ok", "backend": orch.backend.name})
            elif self.path == "/status":
                refused = self._refusal(needs_body=False)
                if refused is not None:
                    log.warning("status request refused: %s", refused[1])
                    self._send(refused[0], {"error": refused[1]})
                    return
                try:
                    self._send(200, _status(monitor))
                except Exception as exc:  # noqa: BLE001
                    log.exception("status request failed")
                    self._send(500, {"error": str(exc)})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if self.path != "/chat":
                self._send(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                length = -1
            if not 0 <= length <= _MAX_BODY:
                self.close_connection = True
                self._send(413, {"error": "bad or too large Content-Length"})
                return
            # Read the body even when refusing: closing a socket with unread data
            # resets the connection, and the caller never sees the error reply.
            body = self.rfile.read(length)
            refused = self._refusal()
            if refused is not None:
                log.warning("chat request refused: %s", refused[1])
                self._send(refused[0], {"error": refused[1]})
                return
            with span("nandi.http.chat"):
                try:
                    try:
                        data = json.loads(body or b"{}")
                    except ValueError:
                        set_attributes(**{"http.status_code": 400})
                        self._send(400, {"error": "invalid JSON body"})
                        return
                    if not isinstance(data, dict):
                        set_attributes(**{"http.status_code": 400})
                        self._send(400, {"error": "JSON body must be an object"})
                        return
                    message = str(data.get("message", "")).strip()
                    session = str(data.get("session") or orch.config.get(
                        "app", "default_session", default="default"))
                    if not message:
                        set_attributes(**{"http.status_code": 400})
                        self._send(400, {"error": "missing 'message'"})
                        return
                    reply = orch.handle(message, session)
                    set_attributes(**{"http.status_code": 200})
                    self._send(200, {"reply": reply, "session": session})
                except Exception as exc:  # noqa: BLE001
                    log.exception("chat request failed")
                    set_attributes(**{"http.status_code": 500})
                    self._send(500, {"error": str(exc)})

        def log_message(self, *args):  # silence default stderr logging
            return

    return Handler


def serve(orch: Orchestrator, host: str = "127.0.0.1", port: int = 8765,
          token: str | None = None, monitor=None) -> None:
    token = token or load_or_create_token(token_path(orch.config))
    allowed = None if host in _ANY_HOSTS else _LOCAL_HOSTS | {host.lower()}
    server = ThreadingHTTPServer((host, port), _make_handler(orch, token, allowed, monitor))
    log.info("Nandi service listening on http://%s:%d (backend=%s)", host, port, orch.backend.name)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
        server.shutdown()
