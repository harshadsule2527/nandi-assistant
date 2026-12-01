"""Build model backends from config, with graceful fallback."""

from __future__ import annotations

from ..logging_setup import get_logger
from .base import ModelBackend
from .cloud_backend import CloudBackend
from .mock_backend import MockBackend
from .ollama_backend import OllamaBackend, is_cloud_model

log = get_logger("leo.models.factory")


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
        )
    if name == "mock":
        return MockBackend()
    if name == "cloud":
        c = config.get("models", "cloud", default={})
        return CloudBackend(
            enabled=c.get("enabled", False),
            provider=c.get("provider", "none"),
            model=c.get("model", ""),
        )
    raise ValueError(f"Unknown model backend: {name!r}")


def build_backend(config, which: str | None = None) -> ModelBackend:
    """Return a ready backend.

    Uses ``which`` if given, else ``[models] default``. If the chosen backend
    is unavailable, falls back to ``[models] fallback`` (default: mock).
    """
    chosen = which or config.get("models", "default", default="ollama")
    backend = _make(chosen, config)
    if is_cloud_model(getattr(backend, "model", "")):
        log.warning("[models.ollama] model %s is an Ollama cloud model: conversations go to "
                    "Ollama's servers, not just this machine", backend.model)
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
