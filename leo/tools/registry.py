"""Tool registry + dispatch.

``dispatch`` returns the first tool whose ``match`` claims the text, together
with the parsed args, or None if no tool applies. ``function_specs`` and
``resolve_call`` serve model-driven calling: the model sees every tool's
functions and its calls are mapped back to (tool, args).
"""

from __future__ import annotations

from .base import Tool


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        self.tools: list[Tool] = list(tools or [])

    def register(self, tool: Tool) -> None:
        self.tools.append(tool)

    def names(self) -> list[str]:
        return [t.name for t in self.tools]

    def dispatch(self, text: str) -> tuple[Tool, dict] | None:
        for tool in self.tools:
            args = tool.match(text)
            if args is not None:
                return tool, args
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
