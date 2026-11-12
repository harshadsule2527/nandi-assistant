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


@dataclass
class ToolCall:
    """A function call the model asked for (name + JSON arguments)."""

    name: str
    arguments: dict

    def as_dict(self) -> dict:
        return {"function": {"name": self.name, "arguments": self.arguments}}


class ModelBackend(ABC):
    """Common interface for every model backend.

    Implementations must stream: ``generate`` yields text chunks as they are
    produced so the voice/text layers can start speaking/printing immediately.

    Backends that can call functions set ``supports_tools`` and implement
    ``generate_with_tools``, which yields text chunks and ``ToolCall`` objects.
    """

    name: str = "base"
    supports_tools: bool = False

    def generate_with_tools(self, messages: list[dict], tools: list[dict],
                            **opts) -> Iterator["str | ToolCall"]:
        """Yield text chunks and/or ``ToolCall``s. ``messages`` are raw dicts
        (they may carry ``tool_calls`` / ``role: tool`` entries)."""
        raise NotImplementedError

    @abstractmethod
    def available(self) -> bool:
        """Return True if this backend can currently serve requests."""

    @abstractmethod
    def generate(self, messages: list[Message], **opts) -> Iterator[str]:
        """Yield response text chunks for the given conversation."""

    def complete(self, messages: list[Message], **opts) -> str:
        """Convenience: collect the full streamed response into one string."""
        return "".join(self.generate(messages, **opts))
