"""The dashboard's link to Nandi's own HTTP service (``python -m nandi serve``).

The command box on the dashboard sends what you type to the service's ``POST /chat``, the
same endpoint ``python -m nandi chat --remote`` uses. The dashboard server makes that call,
not the browser: the service refuses requests from web pages (any ``Origin`` header) and needs
the token in ``data/service.token``, which never reaches the page.

``probe()`` asks the service's ``/health`` so the page can say whether typing will work,
instead of finding out when a message fails.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Callable

TOKEN_HEADER = "X-Nandi-Token"
SESSION = "dashboard"


class ServiceClient:
    def __init__(self, url: str, token: Callable[[], str], chat_timeout: float = 180.0):
        self.url = url.rstrip("/")
        self._token = token          # read on each call: the token file appears on the service's first run
        self.chat_timeout = chat_timeout

    def probe(self, timeout: float = 1.5) -> dict:
        out = {"url": self.url, "reachable": False, "checked": time.time()}
        try:
            with urllib.request.urlopen(f"{self.url}/health", timeout=timeout) as r:
                body = json.loads(r.read() or b"{}")
            out.update(reachable=body.get("status") == "ok", backend=body.get("backend"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            out["error"] = _reason(exc)
        return out

    def chat(self, message: str) -> tuple[int, dict]:
        """Send one message; (HTTP status, body). Never raises for a service that's down."""
        try:
            token = self._token()
        except OSError:
            token = ""
        if not token:
            return 503, {"error": "Nandi's service hasn't created its token yet: start python -m nandi serve once."}
        req = urllib.request.Request(
            f"{self.url}/chat", data=json.dumps({"message": message, "session": SESSION}).encode("utf-8"),
            headers={"Content-Type": "application/json", TOKEN_HEADER: token}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.chat_timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                body = json.loads(exc.read() or b"{}")
            except ValueError:
                body = {}
            return exc.code, {"error": body.get("error") or f"the service answered {exc.code}"}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return 503, {"error": f"Nandi's service isn't answering at {self.url} ({_reason(exc)}). "
                                  "Start it with python -m nandi serve."}


def _reason(exc: BaseException) -> str:
    reason = getattr(exc, "reason", None) or exc
    return str(reason)[:160]
