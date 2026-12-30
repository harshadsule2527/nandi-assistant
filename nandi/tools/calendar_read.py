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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .base import Tool, ToolResult
from .schedule import first_conflict

_MATCH_RE = re.compile(
    r"(?:what(?:'s| is)?\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda))"
    r"|(?:my\s+(?:calendar|schedule|agenda))"
    r"|(?:do\s+i\s+have\s+(?:anything|something|plans|meetings?|events?)"
    r"(?:\s+(?:scheduled|planned|on|coming\s+up))?"
    r"(?:\s+(?:today|tomorrow|this\s+week|on\s+my\s+(?:calendar|schedule|agenda)))\b)"
    r"|(?:any(?:thing)?\s+(?:on\s+)?(?:my\s+)?(?:calendar|schedule|agenda))",
    re.IGNORECASE,
)


def _parse_dt(value: str) -> datetime | None:
    value = value.strip()
    is_utc = value.endswith("Z")
    v = value[:-1] if is_utc else value
    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M", "%Y%m%d"):
        try:
            dt = datetime.strptime(v, fmt)
            if is_utc and fmt != "%Y%m%d":
                return dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
            return dt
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


def _event_time(value: str, field: str, *, strict=False) -> datetime | None:
    """Keep the source zone until recurrence expansion, including across DST."""
    value = value.strip()
    stamp = _parse_dt(value.removesuffix("Z"))
    if stamp is None or len(value) == 8:
        return stamp
    if value.endswith("Z"):
        return stamp.replace(tzinfo=timezone.utc)
    zone = re.search(r';TZID="?([^";]+)', field, re.I)
    if zone:
        try:
            return stamp.replace(tzinfo=ZoneInfo(zone[1]))
        except (ZoneInfoNotFoundError, ValueError):
            if strict:
                raise ValueError("Unknown calendar time zone") from None
            pass  # unrecognised calendar-specific zone, keep its wall time
    return stamp


def _local(stamp: datetime) -> datetime:
    return stamp.astimezone().replace(tzinfo=None) if stamp.tzinfo else stamp


def _parse_ics(text: str, *, strict=False) -> list[dict]:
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
            field, val = line.split(":", 1)
            key = field.split(";", 1)[0].upper()
            if key == "SUMMARY":
                cur["summary"] = val.strip()
            elif key == "DTSTART":
                cur["start"] = _event_time(val, field, strict=strict)
                cur["all_day"] = len(val.strip()) == 8      # a date with no time: all day
            elif key == "DTEND":
                cur["end"] = _event_time(val, field, strict=strict)
            elif strict and key in {"DURATION", "RDATE", "RECURRENCE-ID"}:
                raise ValueError("Unsupported calendar timing")
            elif key == "RRULE":
                cur["rule"] = val.strip()
            elif key == "EXDATE":
                for item in val.split(","):
                    stamp = _event_time(item, field)
                    if stamp:
                        cur.setdefault("excluded", set()).add(_local(stamp))
            elif key == "STATUS":
                cur["cancelled"] = val.strip().upper() == "CANCELLED"
    return events


def _occurrences(event: dict, lower: datetime, upper: datetime, *, strict=False):
    start = event["start"]
    rule = event.get("rule")
    if not rule:
        return [start]
    try:
        from dateutil.rrule import rrulestr
    except ImportError:
        if strict:
            raise ValueError("Cannot check recurring events") from None
        return [start]  # minimal text-only install
    # Avoid pathological scans for invalid intervals and high-frequency feeds.
    if not re.search(r"(?:^|;)FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(?:;|$)", rule, re.I):
        if strict:
            raise ValueError("Unsupported calendar recurrence")
        return [start]
    if re.search(r"(?:^|;)INTERVAL=(?:0+|-\d+)(?:;|$)", rule, re.I):
        if strict:
            raise ValueError("Invalid calendar interval")
        return [start]
    if start.tzinfo:
        lower, upper = lower.astimezone(start.tzinfo), upper.astimezone(start.tzinfo)
    try:
        return rrulestr(rule, dtstart=start).between(lower, upper, inc=True)
    except (ValueError, TypeError, OverflowError):
        if strict:
            raise ValueError("Invalid calendar recurrence") from None
        return [start]


def events_between(ics_path: str, first: date, last: date, *, strict=False) -> list[dict]:
    """Events overlapping the requested local days, in time order (also used by the
    morning brief). Raises OSError if the file can't be read."""
    text = Path(ics_path).read_text(encoding="utf-8-sig", errors="strict" if strict else "ignore")
    if strict and (not text.strip().startswith("BEGIN:VCALENDAR") or not text.strip().endswith("END:VCALENDAR")
                   or text.count("BEGIN:VEVENT") != text.count("END:VEVENT")):
        raise ValueError("Incomplete calendar export")
    lower = datetime.combine(first, datetime.min.time())
    upper = datetime.combine(last, datetime.min.time()) + timedelta(days=1)
    events = []
    for event in _parse_ics(text, strict=strict):
        start, end = event.get("start"), event.get("end")
        if strict and not event.get("cancelled") and (not start or "end" in event and not end):
            raise ValueError("Invalid calendar time")
        if not start or event.get("cancelled"):
            continue
        duration = timedelta(days=1) if event["all_day"] else timedelta()
        if end:
            duration = (end - start if bool(end.tzinfo) == bool(start.tzinfo)
                        else _local(end) - _local(start))
        if strict and duration < timedelta():
            raise ValueError("Invalid calendar duration")
        for stamp in _occurrences(event, lower - max(duration, timedelta()), upper, strict=strict):
            local, finish = _local(stamp), _local(stamp + duration)
            if local in event.get("excluded", ()) or local >= upper:
                continue
            if local >= lower or finish > lower:
                events.append(dict(event, start=local, end=finish))
    events.sort(key=lambda e: e["start"])
    return events


class CalendarReadTool(Tool):
    name = "calendar_read"
    description = "Read upcoming events from a local .ics calendar file."
    confirm_action = None  # read-only

    def __init__(self, ics_path: str = ""):
        self.ics_path = ics_path

    def match(self, text: str) -> dict | None:
        conflicts = re.fullmatch(
            r"(?:(?:check|show|find)(?: for)?|do i have|are there)?\s*(?:any |my )?"
            r"(?:calendar |schedule )?(?:conflicts?|overlaps?)(?: today| tomorrow| this week)?[?.!]*",
            text.strip(), re.I)
        if not conflicts and not _MATCH_RE.search(text):
            return None
        low = text.lower()
        if "tomorrow" in low:
            window = "tomorrow"
        elif "week" in low:
            window = "week"
        else:
            window = "today"
        return {"window": window, "conflicts": True} if conflicts else {"window": window}

    def _window_bounds(self, window: str) -> tuple[date, date]:
        today = date.today()
        if window == "tomorrow":
            d = today + timedelta(days=1)
            return d, d
        if window == "week":
            return today, today + timedelta(days=6)
        return today, today

    def run(self, args: dict) -> ToolResult:
        ics = Path(self.ics_path).expanduser() if self.ics_path else None
        if ics is None or not ics.exists():
            return ToolResult(
                False,
                "No calendar is configured. Export an .ics file from your calendar "
                "and set [calendar] ics_path in config/nandi.toml.",
            )
        start_day, end_day = self._window_bounds(args.get("window", "today"))
        try:
            events = events_between(str(ics), start_day, end_day)
        except OSError as exc:
            return ToolResult(False, f"Couldn't read the calendar file: {exc}")

        label = args.get("window", "today")
        if not events:
            return ToolResult(True, f"Nothing on your calendar for {label}.")

        conflict = first_conflict(events)
        if args.get("conflicts"):
            return ToolResult(True, conflict or f"I found no overlapping timed events for {label}.")
        lines = [f"Your {label}:"]
        for e in events:
            when = e["start"].strftime("%a %d %b all day" if e["all_day"] else "%a %d %b %H:%M")
            lines.append(f"  {when} - {e.get('summary', '(no title)')}")
        if conflict:
            lines.append(conflict)
        return ToolResult(True, "\n".join(lines), {"count": len(events)})
