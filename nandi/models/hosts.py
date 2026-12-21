"""Loopback address handling for local services (Ollama).

On Windows, ``localhost`` resolves to IPv6 ``::1`` first. Ollama listens on
IPv4 only by default, so every new connection to ``http://localhost:11434``
waits about two seconds for the IPv6 attempt to fail before trying
``127.0.0.1``. Nandi opens a connection per model call, so that delay was added
to every turn. ``prefer_ipv4_loopback`` swaps the name for ``127.0.0.1`` when
something is actually listening there, and otherwise leaves the URL alone.
"""

from __future__ import annotations

import socket
import threading
import time
from urllib.parse import urlsplit, urlunsplit


def prefer_ipv4_loopback(url: str, probe_timeout: float = 0.15) -> str:
    """``http://localhost:PORT`` -> ``http://127.0.0.1:PORT`` if that port is open on IPv4.

    Returns ``url`` unchanged for any other host, for https (the certificate
    names ``localhost``), or when nothing answers on 127.0.0.1 (the service may
    be IPv6-only, or not started yet).
    """
    parts = urlsplit(url)
    if parts.scheme != "http" or (parts.hostname or "").lower() != "localhost":
        return url
    try:
        port = parts.port or 80
    except ValueError:
        return url
    try:
        socket.create_connection(("127.0.0.1", port), timeout=probe_timeout).close()
    except OSError:
        return url
    netloc = f"127.0.0.1:{port}" if parts.port else "127.0.0.1"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


class LocalEndpoint:
    """A base URL that settles on the fast loopback form once the service is up.

    The probe is retried with a short cooldown until it succeeds, so starting Nandi
    before Ollama still ends up on the fast address without stalling every access
    while Ollama is down.
    """

    def __init__(self, url: str, retry_secs: float = 0.0):
        self.configured = url.rstrip("/")
        self._resolved: str | None = None
        self._retry_secs = float(retry_secs)
        self._last_probe = 0.0
        self._lock = threading.Lock()

    @property
    def url(self) -> str:
        with self._lock:
            if self._resolved is not None:
                return self._resolved
            if self._retry_secs > 0:
                now = time.monotonic()
                if self._last_probe and now - self._last_probe < self._retry_secs:
                    return self.configured
                self._last_probe = now
            fast = prefer_ipv4_loopback(self.configured)
            if fast != self.configured or (urlsplit(self.configured).hostname or "").lower() != "localhost":
                self._resolved = fast  # settled: either swapped, or there was nothing to swap
            return fast

    def __str__(self) -> str:
        return self.url
