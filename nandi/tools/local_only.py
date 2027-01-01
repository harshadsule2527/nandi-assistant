"""Explain unavailable actions without sending a request to a model."""

import re

from .base import Tool, ToolResult


class LocalOnlyTool(Tool):
    name = "local_only"
    answers_directly = True
    description = "Explain local-only restrictions."

    def __init__(self, web):
        self.web = web

    def match(self, text: str) -> dict | None:
        if re.fullmatch(r"(?:are you (?:local|offline)|privacy status|is local.only mode on)[?.!]*",
                        text.strip(), re.I):
            return {"status": True}
        if self.web.match(text) or re.match(
                r"^(?:open|launch|browse|google|click|visit|search (?:github|online|the web)|"
                r"upload\b.*\b(?:cloud|drive|dropbox|onedrive|online)|"
                r"run (?:command|ping|the command)|go to https?)\b", text.strip(), re.I):
            return {}
        return None

    def run(self, args: dict) -> ToolResult:
        if args.get("status"):
            return ToolResult(True, "Local-only mode is on. I can still save conversation history "
                              "and memories on this PC.")
        return ToolResult(False, "I can't do that in local-only mode. Web access, app launches "
                          "and general clicking are off.")
