"""Opt-in cloud backend (the heavy-reasoning seam).

Disabled by default to honour Nandi's local-only principle. This is a stub in
Phase 1: it exists so the orchestrator can route to a cloud model later
without structural change. Enabling it is an explicit, per-user decision in
config (``[models.cloud] enabled = true``), never a default.
"""

from __future__ import annotations

from typing import Iterator

from .base import Message, ModelBackend


class CloudBackend(ModelBackend):
    name = "cloud"

    def __init__(self, enabled: bool = False, provider: str = "none", model: str = ""):
        self.enabled = enabled
        self.provider = provider
        self.model = model

    def available(self) -> bool:
        return bool(self.enabled) and self.provider not in ("", "none")

    def generate(self, messages: list[Message], **opts) -> Iterator[str]:
        raise RuntimeError(
            "Cloud backend is not active. It is off by default (local-only). "
            "To enable later: set [models.cloud] enabled = true and a provider "
            "in config/nandi.toml, install the cloud extra, and implement the "
            "provider call here."
        )
        yield  # pragma: no cover - makes this a generator
