"""Tool registry + dispatch.

``dispatch`` returns the first tool whose ``match`` claims the text, together
with the parsed args, or None if no tool applies (the orchestrator then falls
back to the model).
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
