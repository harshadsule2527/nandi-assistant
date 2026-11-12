"""Memory tools: explicitly save a fact, or recall what Leo knows.

Both are safe (they only touch Leo's own long-term store). Automatic retrieval
also happens on every chat turn; these give the user direct control:
    "remember that my sister's birthday is June 3"
    "what do you know about my sister"
"""

from __future__ import annotations

import re

from .base import Tool, ToolResult, function_spec

_REMEMBER_RE = re.compile(
    r"^\s*(?:remember|note|keep in mind)\s+(?:that\s+)?(?P<fact>.+)$",
    re.IGNORECASE,
)
_RECALL_RE = re.compile(
    r"^\s*(?:what\s+do\s+you\s+(?:know|remember)\s+about|recall|what\s+did\s+i\s+tell\s+you\s+about)"
    r"\s+(?P<topic>.+?)\s*\??\s*$",
    re.IGNORECASE,
)


class RememberTool(Tool):
    name = "remember"
    description = "Save a fact to long-term memory."
    confirm_action = None  # safe: writes only to Leo's own memory

    def __init__(self, ltm):
        self.ltm = ltm

    def match(self, text: str) -> dict | None:
        m = _REMEMBER_RE.match(text)
        if not m:
            return None
        fact = m.group("fact").strip().strip('"\'')
        return {"fact": fact} if fact else None

    def functions(self) -> list[dict]:
        return [function_spec(
            "remember",
            "Save a fact or preference about the user to long-term memory, when they ask you to "
            "remember something.",
            {"fact": {"type": "string", "description": "The fact, as a full sentence."}},
            ["fact"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        fact = str(arguments.get("fact", "")).strip()
        return {"fact": fact} if fact else None

    def run(self, args: dict) -> ToolResult:
        rid = self.ltm.add(args["fact"], meta={"source": "user"})
        return ToolResult(True, f"Got it - I'll remember that.", {"id": rid})


class RecallTool(Tool):
    name = "recall"
    description = "Recall facts from long-term memory."
    confirm_action = None  # read-only

    def __init__(self, ltm, top_k: int = 4, min_score: float = 0.1):
        self.ltm = ltm
        self.top_k = top_k
        self.min_score = min_score

    def match(self, text: str) -> dict | None:
        m = _RECALL_RE.match(text)
        if not m:
            return None
        topic = m.group("topic").strip().strip('"\'')
        return {"topic": topic} if topic else None

    def run(self, args: dict) -> ToolResult:
        hits = self.ltm.search(args["topic"], k=self.top_k, min_score=self.min_score)
        if not hits:
            return ToolResult(True, f"I don't have anything saved about \"{args['topic']}\".")
        lines = ["Here's what I remember:"]
        lines.extend(f"  - {h.text}" for h in hits)
        return ToolResult(True, "\n".join(lines), {"count": len(hits)})
