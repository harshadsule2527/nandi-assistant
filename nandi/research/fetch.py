"""The research agent's only way onto the internet.

Nandi is local-first: besides this, only internet access (``nandi.tools.web``, off until you
turn it on) goes online. The research agent reads public
release information, and every request it makes goes through ``Fetcher``, which
enforces the online policy:

* HTTPS GET only, to hosts on ``[research] allowed_hosts`` (a redirect to any other host
  is refused, not followed);
* no cookies, no credentials, no personal details: a generic User-Agent, and the URL
  carries nothing but public package and project names;
* a size cap and a timeout per request;
* every request logged (and the run audited by the agent), so you can see exactly what
  Nandi fetched.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from ..logging_setup import get_logger

log = get_logger("nandi.research.fetch")

USER_AGENT = "Nandi-research/1.0 (local assistant; release watcher)"


class OnlinePolicyError(PermissionError):
    """A request the online policy doesn't allow."""


def host_allowed(url: str, allowed_hosts: list[str]) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        return False
    return any(host == h or host.endswith("." + h) for h in (a.lower().strip() for a in allowed_hosts))


class _PolicyRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts: list[str]):
        self._allowed = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not host_allowed(newurl, self._allowed):
            raise OnlinePolicyError(f"redirect to {newurl} refused: host not in [research] allowed_hosts")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Fetcher:
    def __init__(self, allowed_hosts: list[str], timeout: float = 20.0,
                 max_bytes: int = 5_000_000, opener=None):
        self.allowed_hosts = list(allowed_hosts)
        self.timeout = timeout
        self.max_bytes = max_bytes
        # No cookie or auth handlers: nothing identifying is ever sent.
        self._opener = opener or urllib.request.build_opener(_PolicyRedirects(self.allowed_hosts))
        self.fetched: list[str] = []
        self.failed: list[str] = []

    def get(self, url: str) -> bytes:
        if not host_allowed(url, self.allowed_hosts):
            raise OnlinePolicyError(f"{url} refused: only https to {self.allowed_hosts} is allowed "
                                    "([research] allowed_hosts)")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method="GET")
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                data = resp.read(self.max_bytes + 1)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.failed.append(url)
            log.info("research fetch failed", extra={"url": url, "error": str(exc)})
            raise
        if len(data) > self.max_bytes:
            self.failed.append(url)
            raise ValueError(f"{url} is larger than {self.max_bytes} bytes")
        self.fetched.append(url)
        log.info("research fetch", extra={"url": url, "bytes": len(data)})
        return data

    def get_json(self, url: str):
        return json.loads(self.get(url).decode("utf-8"))
