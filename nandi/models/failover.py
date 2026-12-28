"""Use the local model whenever it is up, and the fallback only while it isn't.

``build_backend`` used to pick a backend once, at start: if Ollama wasn't running yet (just
after the PC boots, say) Nandi answered from the offline mock for the rest of the session, even
after Ollama came up a minute later. ``FailoverBackend`` keeps both and decides per request:

* every ``probe_secs`` (10 s) a background check asks Ollama whether it answers, and switches
  to it as soon as it does (then warms the model, so your next request isn't slow) — and to the
  fallback when it stops;
* a request that finds Ollama gone before anything was said is answered by the fallback right
  away, instead of failing.

Everything that isn't a request (the model's name, which models are pulled, ...) is asked of
the primary backend, so the heavy model and the health checks see Ollama as usual.
"""

from __future__ import annotations

import threading
import urllib.error
from typing import Callable, Iterator

from ..logging_setup import get_logger
from ..observability import emit_event
from .base import Message, ModelBackend, ToolCall

log = get_logger("nandi.models.failover")


def unreachable(exc: BaseException) -> bool:
    """True when ``exc`` means the server isn't there (not a bad request or a model error)."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, (urllib.error.URLError, ConnectionError, TimeoutError)) \
                and not isinstance(exc, urllib.error.HTTPError):
            return True
        exc = exc.__cause__ or exc.__context__
    return False


class FailoverBackend(ModelBackend):
    def __init__(self, primary: ModelBackend, fallback: ModelBackend, probe_secs: float = 10.0,
                 on_change: Callable[[bool], None] | None = None, up: bool | None = None):
        self.primary = primary
        self.fallback = fallback
        self.probe_secs = max(1.0, float(probe_secs))
        self.on_change = on_change    # called with True when the primary comes back, False when it goes
        self._up = primary.available() if up is None else bool(up)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._initialized = threading.Event()
        self._initialized.set()
        self._thread: threading.Thread | None = None

    # -- which one answers ---------------------------------------------------------
    @property
    def up(self) -> bool:
        return self._up

    @property
    def active(self) -> ModelBackend:
        return self.primary if self._up else self.fallback

    @property
    def name(self) -> str:  # type: ignore[override]
        return self.active.name

    @property
    def supports_tools(self) -> bool:  # type: ignore[override]
        return getattr(self.active, "supports_tools", False)

    @property
    def model(self) -> str | None:
        return getattr(self.primary, "model", None) if self._up else None

    def __getattr__(self, item):
        # Only reached for attributes this class doesn't have: host, has_model, loaded_models, ...
        if item in ("primary", "fallback"):
            raise AttributeError(item)
        return getattr(self.primary, item)

    def available(self) -> bool:
        return self.active.available()

    def _set(self, up: bool, why: str) -> None:
        with self._lock:
            if up == self._up:
                return
            self._up = up
        if up:
            log.warning("%s is answering again: back to real answers (%s)",
                        self.primary.name, getattr(self.primary, "model", ""))
            emit_event("model.back", self.primary.name, status="ok", trace_id="", span_id="",
                       summary=f"{self.primary.name} is answering again",
                       details={"model": getattr(self.primary, "model", None)})
        else:
            log.warning("%s stopped answering (%s): using the %s fallback until it's back "
                        "(checking every %.0f s)", self.primary.name, why, self.fallback.name,
                        self.probe_secs)
            emit_event("model.fallback", self.primary.name, status="error", trace_id="", span_id="",
                       summary=f"{self.primary.name} stopped answering ({why}); using the "
                               f"{self.fallback.name} fallback",
                       details={"model": getattr(self.primary, "model", None),
                                "fallback": self.fallback.name, "reason": why})
        if self.on_change is not None:
            try:
                self.on_change(up)
            except Exception:  # noqa: BLE001 - a failing hook must not stop the switch
                log.exception("backend switch hook failed")

    def check(self) -> bool:
        """Ask the primary whether it answers, and switch if that changed. Returns ``up``."""
        try:
            ok = bool(self.primary.available())
        except Exception:  # noqa: BLE001 - a broken check means it isn't answering
            ok = False
        self._set(ok, "not reachable")
        return ok

    # -- the background check -------------------------------------------------------
    def wait_for_startup(self, timeout: float | None = None) -> bool:
        """Wait only for the initial local server launch, never for later recoveries."""
        return self._initialized.wait(timeout)

    def start(self, startup: Callable[[threading.Event], bool] | None = None) -> "FailoverBackend":
        with self._lock:
            if self._thread is None:
                self._stop.clear()
                if startup is not None:
                    self._initialized.clear()
                self._thread = threading.Thread(target=self._loop, args=(startup,),
                                                name="nandi-backend-check", daemon=True)
                self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            t = self._thread
            self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=2)

    def _loop(self, startup) -> None:
        if startup is not None:
            try:
                # The initial warmup waits here. A recovery hook would load the model twice.
                self._up = bool(startup(self._stop))
            except Exception:  # noqa: BLE001 - keep probing after an unsuccessful startup
                log.exception("Local model server startup failed")
            finally:
                self._initialized.set()
        while not self._stop.wait(self.probe_secs):
            self.check()

    # -- requests --------------------------------------------------------------------
    def _serve(self, call: Callable[[ModelBackend], Iterator]) -> Iterator:
        if self._up:
            started = False
            try:
                for item in call(self.primary):
                    started = True
                    yield item
                return
            except Exception as exc:
                if started or not unreachable(exc):
                    raise
                self._set(False, str(exc.__cause__ or exc)[:120])
        yield from call(self.fallback)

    def generate(self, messages: list[Message], **opts) -> Iterator[str]:
        return self._serve(lambda b: b.generate(messages, **opts))

    def generate_with_tools(self, messages: list[dict], tools: list[dict],
                            **opts) -> Iterator[str | ToolCall]:
        def call(b: ModelBackend):
            if getattr(b, "supports_tools", False):
                return b.generate_with_tools(messages, tools, **opts)
            # The fallback can't call tools: it answers as plain chat. (Raising "can't call
            # tools" here would make the orchestrator turn tools off for good.)
            plain = [Message(m["role"], m["content"]) for m in messages
                     if m.get("role") in ("system", "user", "assistant") and isinstance(m.get("content"), str)
                     and m.get("content")]
            return b.generate(plain, **opts)
        return self._serve(call)
