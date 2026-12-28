"""Build model backends from config, with graceful fallback."""

from __future__ import annotations

import time

from ..logging_setup import get_logger
from .base import ModelBackend
from .mock_backend import MockBackend
from .ollama_backend import OllamaBackend, is_cloud_model

log = get_logger("nandi.models.factory")


def _make(name: str, config) -> ModelBackend:
    name = name.lower()
    if name == "ollama":
        o = config.get("models", "ollama", default={})
        return OllamaBackend(
            host=o.get("host", "http://localhost:11434"),
            model=o.get("model", "qwen2.5:7b-instruct"),
            temperature=o.get("temperature", 0.7),
            keep_alive=o.get("keep_alive", "30m"),
            num_predict=o.get("num_predict", 0),
            think=o.get("think", None),
            num_ctx=int(o.get("num_ctx", 0) or 0),
            num_gpu=int(o.get("num_gpu", 0) or 0),
        )
    if name == "mock":
        return MockBackend()
    raise ValueError(f"Unknown model backend: {name!r}")


def start_local_ollama(config, backend, wait_secs: float | None = None,
                       poll_secs: float = 1.0, starter=None, clock=time.monotonic,
                       sleep=time.sleep, stop=None) -> bool:
    """Make sure a local Ollama is answering: if it isn't, run ``ollama serve`` and wait for it
    (just after boot it can take ~30 s to find the GPU). True once it answers. Does nothing for a
    remote host, or with ``[models.ollama] start_if_down = false``."""
    if backend.available():
        return True
    o = config.get("models", "ollama", default={})
    host = getattr(backend, "host", "")
    from ..health.watchdog import OllamaComponent, is_local_url
    if not o.get("start_if_down", True) or not is_local_url(host) or (stop and stop.is_set()):
        return False
    wait = float(o.get("start_wait_secs", 60) if wait_secs is None else wait_secs)
    if starter is None:
        logs = config.resolve_path(config.get("logging", "dir", default="logs"))
        starter = OllamaComponent(host, logs).restart
    try:
        starter()
    except (RuntimeError, OSError) as exc:
        log.warning("Ollama isn't running and couldn't be started: %s", exc)
        return False
    log.warning("Ollama wasn't running: started it, waiting up to %.0f s for it to answer", wait)
    began = clock()
    while clock() - began < wait:
        if stop is None:
            sleep(poll_secs)
        elif stop.wait(poll_secs):
            return False
        if backend.available():
            log.warning("Ollama is up (%.0f s)", clock() - began)
            return True
    log.warning("Ollama didn't answer within %.0f s: starting on the fallback, and switching to "
                "Ollama as soon as it answers", wait)
    return False


def build_live_backend(config) -> ModelBackend:
    """The backend for a running Nandi (voice, chat, serve): like ``build_backend``, but it starts a
    local Ollama that isn't running, and keeps checking for Ollama when it has to start on the
    fallback, switching to it once it answers (``nandi.models.failover``)."""
    chosen = config.get("models", "default", default="ollama")
    fallback_name = config.get("models", "fallback", default="mock")
    if str(chosen).lower() != "ollama" or not fallback_name or fallback_name == chosen:
        return build_backend(config)
    primary = _make("ollama", config)
    if is_cloud_model(getattr(primary, "model", "")):
        log.error("[models.ollama] model %s is an Ollama cloud model and is refused (Nandi is local-first); "
                  "using fallback %r instead", primary.model, fallback_name)
        return _make(fallback_name, config)
    from ..health.watchdog import is_local_url
    from .failover import FailoverBackend
    o = config.get("models", "ollama", default={})
    up = primary.available()

    def launch(stop):
        return start_local_ollama(config, primary, stop=stop)

    startup = launch if not up and o.get("start_if_down", True) and is_local_url(primary.host) else None

    backend = FailoverBackend(primary, _make(fallback_name, config),
                              probe_secs=float(o.get("retry_secs", 10)), up=up).start(startup)
    log.info("Using model backend: %s", "starting local Ollama" if startup else backend.name)
    return backend


def build_backend(config, which: str | None = None) -> ModelBackend:
    """Return a ready backend.

    Uses ``which`` if given, else ``[models] default``. If the chosen backend
    is unavailable, falls back to ``[models] fallback`` (default: mock).
    """
    chosen = which or config.get("models", "default", default="ollama")
    backend = _make(chosen, config)
    if is_cloud_model(getattr(backend, "model", "")):
        log.error("[models.ollama] model %s is an Ollama cloud model and is refused (Nandi is local-first)",
                  backend.model)
        fallback_name = config.get("models", "fallback", default="mock")
        if fallback_name and fallback_name != chosen:
            return _make(fallback_name, config)
        raise ValueError(f"Ollama cloud model {backend.model!r} is not allowed (Nandi runs local models only)")
    if backend.available():
        log.info("Using model backend: %s", backend.name)
        return backend

    fallback_name = config.get("models", "fallback", default="mock")
    if fallback_name and fallback_name != chosen:
        fallback = _make(fallback_name, config)
        if fallback.available():
            log.warning("Backend %r unavailable; falling back to %r.", chosen, fallback_name)
            return fallback

    log.warning("Backend %r unavailable and no usable fallback; returning it anyway.", chosen)
    return backend
