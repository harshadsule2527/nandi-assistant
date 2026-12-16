"""Clock tool: "what time is it?", "what's the date?", answered from this PC's clock.

The model can't know the time: asked "what time is it" at 17:27 on 2026-12-16, qwen2.5:7b
said "The current time is 14:30" twice, without calling the MCP time tool. So the plain
questions take the fast path here and never reach the model. Patterns match the whole
request, so "what time is my meeting" (the calendar) or "remind me at what time" don't come
here. No functions are offered to the model: its tool list (which qwen2.5:7b is sensitive to)
stays as it was, and the MCP time server still answers time-zone questions.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from .base import Tool, ToolResult

_END = r"(?:\s+(?:now|right\s+now|here|today|please))?\s*[?.!]*\s*$"
_TIME_RE = re.compile(
    r"^\s*(?:what(?:'s|\s+is)\s+the\s+time|what\s+time\s+is\s+it|what\s+time\s+it\s+is"
    r"|(?:do\s+you\s+know|tell\s+me)\s+(?:what\s+time\s+it\s+is|the\s+time)|the\s+time"
    r"|current\s+time|time\s+(?:kya|kitna)\s+(?:hua|hai|ho\s+gaya)(?:\s+hai)?"
    r"|kitne\s+baje\s+(?:hai|hain|hue|gaye)?|kya\s+time\s+(?:hua|hai|ho\s+gaya)(?:\s+hai)?)" + _END,
    re.IGNORECASE)
_DATE_RE = re.compile(
    r"^\s*(?:what(?:'s|\s+is)\s+(?:the\s+|today's\s+)?date|what\s+date\s+is\s+(?:it|today)"
    r"|what\s+day\s+is\s+(?:it|today)|which\s+day\s+is\s+(?:it|today)"
    r"|(?:tell\s+me\s+)?today's\s+date|aaj\s+(?:kya\s+)?(?:date|tarikh|tareekh)\s+(?:hai|kya\s+hai)"
    r"|aaj\s+kaun\s+sa\s+din\s+hai)" + _END,
    re.IGNORECASE)


def spoken_time(now: datetime) -> str:
    """"5:28 pm", "12:05 am" (12-hour, as people say it)."""
    hour = now.hour % 12 or 12
    return f"{hour}:{now.minute:02d} {'am' if now.hour < 12 else 'pm'}"


def spoken_date(now: datetime) -> str:
    """"Wednesday, 16 December 2026"."""
    return f"{now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}"


class ClockTool(Tool):
    name = "clock"
    description = "The current time and date, from this PC's clock."
    confirm_action = None  # read-only

    def __init__(self, now: Callable[[], datetime] = datetime.now):
        self.now = now

    def match(self, text: str) -> dict | None:
        text = text.replace("’", "'")
        if _TIME_RE.match(text):
            return {"what": "time"}
        if _DATE_RE.match(text):
            return {"what": "date"}
        return None

    def run(self, args: dict) -> ToolResult:
        now = self.now()
        if args.get("what") == "date":
            return ToolResult(True, f"It's {spoken_date(now)}.", {"date": now.date().isoformat()})
        return ToolResult(True, f"It's {spoken_time(now)}.", {"time": now.strftime("%H:%M")})
