"""Watchdog: restarts Nandi's components when they die (known failures only).

Recovery is deterministic: a dead component is restarted, nothing else. Each
restart waits longer than the last (exponential backoff), and a component that
keeps dying (``max_restarts`` within ``window_secs``) is left down and you are
told, so a crash loop never spins forever or hides a real problem.

Supervised components:

* ``ThreadComponent``: an in-process background loop (the reminder notifier).
  Dead means the thread exited or stopped sending heartbeats (hung).
* ``OllamaComponent``: the local Ollama server. Dead means it stopped
  answering; restarting runs ``ollama serve`` in the background. Only for a
  local Ollama, and only when ``[watchdog] restart_ollama`` is on.

Whole-process crashes (``nandi serve`` / ``nandi voice`` exiting) are handled one
level up, by ``nandi supervise`` (see ``nandi.health.supervisor``).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol
from urllib.parse import urlsplit

from ..logging_setup import get_logger
from ..observability import mark_error, span

log = get_logger("nandi.watchdog")


class Component(Protocol):
    name: str

    def alive(self) -> bool: ...

    def restart(self) -> None: ...


@dataclass
class _State:
    restarts: deque = field(default_factory=deque)
    next_attempt: float = 0.0
    down: bool = False
    gave_up: bool = False


class Watchdog:
    def __init__(self, components: list[Component], max_restarts: int = 5, window_secs: float = 600,
                 backoff_base: float = 5.0, backoff_max: float = 300.0,
                 notify: Callable[[str, str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.components = list(components)
        self.max_restarts = max(1, int(max_restarts))
        self.window = float(window_secs)
        self.backoff_base = float(backoff_base)
        self.backoff_max = float(backoff_max)
        self.notify = notify
        self.clock = clock
        self._state = {c.name: _State() for c in self.components}
        self._lock = threading.Lock()

    def tick(self) -> list[str]:
        """Check every component once; restart the dead ones. Returns restarted names."""
        restarted = []
        with self._lock:
            for comp in self.components:
                if self._check(comp):
                    restarted.append(comp.name)
        return restarted

    def _check(self, comp: Component) -> bool:
        st = self._state[comp.name]
        if st.gave_up:
            return False
        try:
            alive = comp.alive()
        except Exception:  # noqa: BLE001 - a broken probe counts as dead
            log.exception("watchdog probe for %s failed", comp.name)
            alive = False
        if alive:
            if st.down:
                log.info("component back up: %s", comp.name, extra={"component": comp.name})
            st.down = False
            return False
        if not st.down:
            log.warning("component down: %s", comp.name, extra={"component": comp.name})
        st.down = True

        now = self.clock()
        if now < st.next_attempt:
            return False  # backing off
        while st.restarts and now - st.restarts[0] > self.window:
            st.restarts.popleft()
        if len(st.restarts) >= self.max_restarts:
            st.gave_up = True
            log.error("component %s keeps dying (%d restarts in %d min); not restarting it again",
                      comp.name, len(st.restarts), round(self.window / 60),
                      extra={"component": comp.name})
            self._notify("Nandi needs a hand",
                         f"{comp.name} keeps failing, so I stopped restarting it. Check logs/nandi.log.")
            return False

        attempt = len(st.restarts) + 1
        log.warning("restarting %s (attempt %d)", comp.name, attempt,
                    extra={"component": comp.name, "attempt": attempt})
        with span("nandi.watchdog.restart", **{"nandi.component": comp.name, "nandi.attempt": attempt}):
            try:
                comp.restart()
            except Exception as exc:  # noqa: BLE001
                log.exception("restarting %s failed", comp.name)
                mark_error(f"{type(exc).__name__}: {exc}")
        st.restarts.append(now)
        st.next_attempt = now + min(self.backoff_base * 2 ** (attempt - 1), self.backoff_max)
        return True

    def status(self) -> dict[str, str]:
        """name -> "ok" | "down" | "gave_up"."""
        return {name: ("gave_up" if st.gave_up else "down" if st.down else "ok")
                for name, st in self._state.items()}

    def _notify(self, title: str, text: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(title, text)
        except Exception:  # noqa: BLE001
            log.exception("watchdog notification failed")


class ThreadComponent:
    """Adapter for an object with ``alive()`` and ``restart()`` (e.g. ReminderNotifier)."""

    def __init__(self, name: str, target):
        self.name = name
        self.target = target

    def alive(self) -> bool:
        return bool(self.target.alive())

    def restart(self) -> None:
        self.target.restart()


class McpComponent:
    """The MCP servers of this process: dead = one stopped answering a ping;
    restart = reconnect the ones that did."""

    name = "mcp"

    def __init__(self, manager_getter: Callable[[], object] | None = None):
        if manager_getter is None:
            from ..mcp_client import get_manager as manager_getter
        self.manager_getter = manager_getter

    def _down(self, manager) -> list[str]:
        return [n for n in manager.status() if not manager.ping(n)]

    def alive(self) -> bool:
        manager = self.manager_getter()
        return manager is None or not self._down(manager)

    def restart(self) -> None:
        manager = self.manager_getter()
        if manager is None:
            return
        failed = []
        for name in self._down(manager):
            try:
                manager.reconnect(name)
            except Exception as exc:  # noqa: BLE001 - try the others
                failed.append(f"{name}: {exc}")
        if failed:
            raise RuntimeError("; ".join(failed))


def _find_ollama() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform == "win32":  # the Windows installer doesn't always put it on PATH
        local = os.environ.get("LOCALAPPDATA", "")
        candidate = Path(local) / "Programs" / "Ollama" / "ollama.exe"
        if local and candidate.exists():
            return str(candidate)
    return None


def is_local_url(url: str) -> bool:
    return (urlsplit(url).hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}


class OllamaComponent:
    name = "ollama"

    def __init__(self, host: str, log_dir: str | Path, executable: str | None = None,
                 timeout: float = 3.0):
        from ..models.hosts import LocalEndpoint

        self._endpoint = LocalEndpoint(host)
        self.log_dir = Path(log_dir)
        self.executable = executable
        self.timeout = timeout

    def alive(self) -> bool:
        try:
            req = urllib.request.Request(f"{self._endpoint.url}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status == 200
        except Exception:  # noqa: BLE001 - unreachable means down
            return False

    def restart(self) -> None:
        exe = self.executable or _find_ollama()
        if not exe:
            raise RuntimeError("ollama is not installed or not on PATH")
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.log_dir / "ollama-serve.log"
        try:
            if log_path.exists() and log_path.stat().st_size > 5 * 1024 * 1024:
                log_path.replace(log_path.with_suffix(".log.1"))
        except OSError:
            pass
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        with log_path.open("ab") as out:
            # Detached on purpose: Ollama keeps running if Nandi exits.
            subprocess.Popen([exe, "serve"], stdin=subprocess.DEVNULL, stdout=out,
                             stderr=subprocess.STDOUT, close_fds=True, **kwargs)
        log.info("started ollama serve", extra={"executable": exe})
