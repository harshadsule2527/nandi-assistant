"""Tool registry + dispatch.

``dispatch`` returns the first tool whose ``match`` claims the text, together
with the parsed args, or None if no tool applies. ``function_specs`` and
``resolve_call`` serve model-driven calling: the model sees every tool's
functions and its calls are mapped back to (tool, args).
"""

from __future__ import annotations

import re

from .base import Tool

_POLITE_LEAD = re.compile(
    r"^\s*(?:(?:hey|hi|ok|okay|so|and|now|nandi)[\s,]+)*"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+|kindly\s+|just\s+)*"
    r"|i\s+(?:want|need)\s+you\s+to\s+|i(?:'d|\s+would)\s+like\s+you\s+to\s+"
    r"|(?:please|kindly|just)\s+)+",
    re.IGNORECASE,
)
_POLITE_TAIL = re.compile(
    r"(?:[\s,]+(?:for\s+me|please|thanks|thank\s+you|right\s+now|now))+\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def strip_politeness(text: str) -> str:
    """"Can you please open notepad for me?" -> "open notepad"."""
    bare = _POLITE_LEAD.sub("", text.replace("’", "'"), count=1)
    bare = _POLITE_TAIL.sub("", bare, count=1)
    return bare.strip().rstrip(".!?").strip()


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        self._static: list[Tool] = list(tools or [])
        self._providers: list = []

    @property
    def tools(self) -> list[Tool]:
        """Registered tools plus whatever the providers currently offer (MCP tools
        follow their servers connecting and reconnecting)."""
        out = list(self._static)
        for provider in self._providers:
            try:
                out.extend(provider())
            except Exception:  # noqa: BLE001 - a broken provider must not hide the other tools
                import logging
                logging.getLogger("nandi.tools").exception("tool provider failed")
        return out

    def register(self, tool: Tool) -> None:
        self._static.append(tool)

    def add_provider(self, provider) -> None:
        """``provider()`` returns a list of tools, asked afresh each time."""
        self._providers.append(provider)

    def names(self) -> list[str]:
        return [t.name for t in self.tools]

    def dispatch(self, text: str) -> tuple[Tool, dict] | None:
        # Spoken requests come wrapped in politeness ("can you please open
        # notepad for me?"); try the bare command too, so they take the fast
        # path instead of depending on the model to call the tool.
        candidates = [text]
        bare = strip_politeness(text)
        if bare and bare != text:
            candidates.append(bare)
        tools = self.tools
        for candidate in candidates:
            for tool in tools:
                args = tool.match(candidate)
                if args is not None:
                    return tool, args
        return None

    def lookup_first(self, text: str) -> tuple[str, dict] | None:
        """The (function, arguments) call to make before the model answers ``text``, if a
        tool asks for one (see ``Tool.lookup_first``)."""
        candidates = [text]
        bare = strip_politeness(text)
        if bare and bare != text:
            candidates.append(bare)
        tools = self.tools
        for candidate in candidates:
            for tool in tools:
                call = tool.lookup_first(candidate)
                if call is not None and self.resolve_call(*call) is not None:
                    return call
        return None

    def function_specs(self) -> list[dict]:
        return [spec for tool in self.tools for spec in tool.functions()]

    def resolve_call(self, function: str, arguments: dict) -> tuple[Tool, dict] | None:
        """Map a model function call to (tool, args), or None if unknown/invalid."""
        for tool in self.tools:
            if any(s["function"]["name"] == function for s in tool.functions()):
                args = tool.args_for(function, arguments or {})
                return (tool, args) if args is not None else None
        return None
