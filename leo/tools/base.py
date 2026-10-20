"""Tool interface.

A tool self-identifies via ``match`` (returns parsed args if it handles the
text, else None) and executes via ``run``. Phase 1 routing is deterministic
(keyword/regex matching) so it works offline and is fully testable; Phase 2
can upgrade to model-driven function calling behind the same interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class ToolResult:
    ok: bool
    message: str
    data: dict | None = None


class Tool(ABC):
    name: str = "tool"
    description: str = ""
    # Action class checked against the permission gate's confirmation list.
    # None means "no confirmation needed" (safe/read-only tools).
    confirm_action: str | None = None

    @abstractmethod
    def match(self, text: str) -> dict | None:
        """Return parsed args if this tool handles ``text``, else None."""

    @abstractmethod
    def run(self, args: dict) -> ToolResult:
        """Execute the tool with matched args."""
