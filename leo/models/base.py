"""Model backend interface — the seam that keeps Leo model-agnostic."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator


@dataclass
class Message:
    """A single chat message."""

    role: str  # "system" | "user" | "assistant"
    content: str

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


class ModelBackend(ABC):
    """Common interface for every model backend.

    Implementations must stream: ``generate`` yields text chunks as they are
    produced so the voice/text layers can start speaking/printing immediately.
    """

    name: str = "base"

    @abstractmethod
    def available(self) -> bool:
        """Return True if this backend can currently serve requests."""

    @abstractmethod
    def generate(self, messages: list[Message], **opts) -> Iterator[str]:
        """Yield response text chunks for the given conversation."""

    def complete(self, messages: list[Message], **opts) -> str:
        """Convenience: collect the full streamed response into one string."""
        return "".join(self.generate(messages, **opts))
