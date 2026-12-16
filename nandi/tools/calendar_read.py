"""Calendar read tool: read upcoming events from a local .ics file.

Read-only and fully offline. Point it at an iCalendar file exported from your
calendar app (config [calendar] ics_path). A minimal VEVENT parser extracts
summary + start/end; live Outlook/Google integration is a later (Phase 2)
connector. Understands phrases like:
    "what's on my calendar"
    "what's my schedule today"
    "do I have anything tomorrow"
    "my agenda this week"
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

from .base import Tool, ToolResult

_MATCH_RE = re.compile(
    r"(?:what(?:'s| is)?\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda))"
    r"|(?:my\s+(?:calendar|schedule|agenda))"
    r"|(?:do\s+i\s+have\s+(?:anything|something|plans).*)"
    r"|(?:any(?:thing)?\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule))",
    re.IGNORECASE,
)


def _parse_dt(value: str) -> datetime | None:
    value = value.strip()
    # Strip a trailing Z (UTC) and any fractional/again keep basic.
    v = value.rstrip("Z")
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M", "%Y%m%d"):
        try:
            return datetime.strptime(v, fmt)
        except ValueError:
            continue
    return None


def _unfold(text: str) -> list[str]:
    """iCalendar line unfolding: continuation lines start with space/tab."""
    out: list[str] = []
    for raw in text.splitlines():
        if raw[:1] in (" ", "\t") and out:
            out[-1] += raw[1:]
        else:
            out.append(raw)
    return out


def _parse_ics(text: str) -> list[dict]:
    events: list[dict] = []
    cur: dict | None = None
    for line in _unfold(text):
        if line.startswith("BEGIN:VEVENT"):
            cur = {}
        elif line.startswith("END:VEVENT"):
            if cur is not None:
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            key = key.split(";", 1)[0].upper()  # drop params like ;TZID=...
            if key == "SUMMARY":
                cur["summary"] = val.strip()
            elif key == "DTSTART":
                cur["start"] = _parse_dt(val)
                cur["all_day"] = len(val.strip()) == 8      # a date with no time: all day
            elif key == "DTEND":
                cur["end"] = _parse_dt(val)
    return events


def events_between(ics_path: str, first: date, last: date) -> list[dict]:
    """Events starting on the days ``first``..``last``, in time order (also used by the
    morning brief). Raises OSError if the file can't be read."""
    text = Path(ics_path).read_text(encoding="utf-8", errors="ignore")
    events = [e for e in _parse_ics(text) if e.get("start") and first <= e["start"].date() <= last]
    events.sort(key=lambda e: e["start"])
    return events


class CalendarReadTool(Tool):
    name = "calendar_read"
    description = "Read upcoming events from a local .ics calendar file."
    confirm_action = None  # read-only

    def __init__(self, ics_path: str = ""):
        self.ics_path = ics_path

    def match(self, text: str) -> dict | None:
        if not _MATCH_RE.search(text):
            return None
        low = text.lower()
        if "tomorrow" in low:
            window = "tomorrow"
        elif "week" in low:
            window = "week"
        else:
            window = "today"
        return {"window": window}

    def _window_bounds(self, window: str) -> tuple[date, date]:
        today = date.today()
        if window == "tomorrow":
            d = today + timedelta(days=1)
            return d, d
        if window == "week":
            return today, today + timedelta(days=6)
        return today, today

    def run(self, args: dict) -> ToolResult:
        if not self.ics_path or not Path(self.ics_path).exists():
            return ToolResult(
                False,
                "No calendar is configured. Export an .ics file from your calendar "
                "and set [calendar] ics_path in config/nandi.toml.",
            )
        start_day, end_day = self._window_bounds(args.get("window", "today"))
        try:
            events = events_between(self.ics_path, start_day, end_day)
        except OSError as exc:
            return ToolResult(False, f"Couldn't read the calendar file: {exc}")

        label = args.get("window", "today")
        if not events:
            return ToolResult(True, f"Nothing on your calendar for {label}.")

        lines = [f"Your {label}:"]
        for e in events:
            when = e["start"].strftime("%a %d %b %H:%M")
            lines.append(f"  {when} - {e.get('summary', '(no title)')}")
        return ToolResult(True, "\n".join(lines), {"count": len(events)})
