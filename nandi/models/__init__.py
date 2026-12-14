"""Pluggable model backends.

The orchestrator talks only to the ``ModelBackend`` interface, so local (Ollama) and
offline (mock) backends are interchangeable. Nandi uses no cloud or paid models.
"""

from .base import Message, ModelBackend
from .factory import build_backend, build_live_backend

__all__ = ["Message", "ModelBackend", "build_backend", "build_live_backend"]
