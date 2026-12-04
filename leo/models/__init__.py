"""Pluggable model backends.

The orchestrator talks only to the ``ModelBackend`` interface, so local
(Ollama), offline (mock), and opt-in cloud backends are interchangeable.
"""

from .base import Message, ModelBackend
from .factory import build_backend, build_live_backend

__all__ = ["Message", "ModelBackend", "build_backend", "build_live_backend"]
