"""One explicit, session-scoped bookmark. Only direct requests can change it."""

import re

from ..redact import redact
from .base import Tool, ToolResult


class CheckpointTool(Tool):
    name = "checkpoint"
    description = "Save or recall where you left off in this conversation."
    answers_directly = True

    def __init__(self, memory):
        self.memory = memory

    def match(self, text: str) -> dict | None:
        text = text.strip().rstrip(".!?").strip()
        if re.fullmatch(r"where (?:did we leave off|were we)|read my checkpoint|"
                        r"hum kah[a]+n? (?:the|ruke the)", text, re.I):
            return {"op": "read"}
        if re.fullmatch(r"clear my checkpoint", text, re.I):
            return {"op": "clear"}
        save = re.fullmatch(r"save my place(?:[\s,:-]+(.+))?", text, re.I | re.S)
        if save:
            return {"op": "save", "note": redact(" ".join((save[1] or "").split()))}
        return None

    def validate(self, args: dict) -> ToolResult | None:
        if args["op"] == "save" and not 1 <= len(args["note"]) <= 400:
            return ToolResult(False, 'Say "save my place" followed by a short note of up to 400 characters.')
        return None

    def confirm_action_for(self, args: dict) -> str | None:
        return {"save": "overwrite", "clear": "delete"}.get(args["op"])

    def describe(self, args: dict) -> str:
        if args["op"] == "save":
            return f'set your checkpoint to "{args["note"]}", replacing any previous one'
        return "clear your checkpoint" if args["op"] == "clear" else "read your checkpoint"

    def run(self, args: dict) -> ToolResult:
        session = args["session"]
        if args["op"] == "read":
            note = self.memory.checkpoint(session)
            return ToolResult(True, f"You left this note. {note}" if note else
                              'No checkpoint yet. Say "save my place" and tell me the next step.')
        if args["op"] == "clear":
            self.memory.set_checkpoint(session, None)
            return ToolResult(True, "Checkpoint cleared. Your chat history is unchanged.")
        self.memory.set_checkpoint(session, args["note"])
        return ToolResult(True, 'Saved. Ask "where did we leave off?" when you come back.')
