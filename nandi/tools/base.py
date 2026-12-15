"""Tool interface.

A tool self-identifies via ``match`` (returns parsed args if it handles the
text, else None) and executes via ``run``. ``match`` is the fast, deterministic
path for common phrasings; anything it doesn't claim can still reach the tool
through model-driven function calling (``functions`` / ``args_for``).

Tools that change the system also implement ``validate`` (fail fast before
asking for confirmation) and ``describe`` (the question Nandi asks), and may
pick their action class per call via ``confirm_action_for``. Slow tools can say
something first (``heads_up``), and a tool whose message is the whole reply sets
``answers_directly``.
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
    # True when the tool's message IS the reply (screen reading): when the model called it,
    # the turn ends on its result instead of the model rewording it.
    answers_directly: bool = False

    @abstractmethod
    def match(self, text: str) -> dict | None:
        """Return parsed args if this tool handles ``text``, else None."""

    @abstractmethod
    def run(self, args: dict) -> ToolResult:
        """Execute the tool with matched args."""

    def confirm_action_for(self, args: dict) -> str | None:
        """Action class for these args (defaults to the tool-wide one)."""
        return self.confirm_action

    def validate(self, args: dict) -> ToolResult | None:
        """Return a failed result if ``args`` can't run (checked BEFORE asking
        for confirmation, so Nandi never asks to do something impossible)."""
        return None

    def describe(self, args: dict) -> str:
        """Human-readable summary of what ``run(args)`` would do."""
        return f"run {self.name}"

    def heads_up(self, args: dict) -> str | None:
        """Something to say before a slow ``run`` starts ("Let me look."), or None."""
        return None

    # -- model-driven calling ---------------------------------------------------
    # A tool can also be offered to the model as one or more functions. The
    # model's call is converted to the same ``args`` that ``match`` produces,
    # so it goes through the exact same validate / confirm / run path.

    def functions(self) -> list[dict]:
        """Function specs (Ollama/OpenAI ``tools`` format) offered to the model."""
        return []

    def args_for(self, function: str, arguments: dict) -> dict | None:
        """Convert a model call of ``function`` into this tool's ``args``
        (None if the call can't be understood)."""
        return None

    def lookup_first(self, text: str) -> tuple[str, dict] | None:
        """A (function, arguments) call to make BEFORE the model answers ``text``, so it
        answers from the result instead of from memory (e.g. a web search for "who won the
        match yesterday": small models answer that from stale knowledge otherwise)."""
        return None


def function_spec(name: str, description: str, properties: dict,
                  required: list[str] | None = None) -> dict:
    """Build one function spec for ``Tool.functions``."""
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(required or [])},
    }}
