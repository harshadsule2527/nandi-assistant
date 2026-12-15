"""Spoken time periods for app usage: "today", "yesterday", "this week", "last week",
"this month", "last month", "the last 7 days", "on Monday", "the day before yesterday"."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

# The period phrase as it ends a request ("... chrome yesterday", "... in the last 3 days").
PERIOD_RE = re.compile(
    r"(?:\s+|^)(?:(?:for|in|during|over|from)\s+)?(?P<period>"
    r"(?:so\s+far\s+)?today(?:\s+so\s+far)?|so\s+far"
    r"|(?:the\s+)?day\s+before\s+yesterday|yesterday"
    r"|this\s+week|last\s+week|(?:the\s+)?(?:last|past)\s+week"
    r"|this\s+month|last\s+month"
    r"|(?:the\s+)?(?:last|past)\s+\d{1,3}\s+days"
    r"|(?:on\s+|last\s+)?(?:" + "|".join(_WEEKDAYS) + r"))\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Period:
    first: dt.date
    last: dt.date
    label: str          # how to say it: "today", "yesterday", "this week", "on Monday"

    @property
    def is_today(self) -> bool:
        return self.label == "today"

    def days(self) -> list[str]:
        """Every day in the period, as stored (ISO dates)."""
        n = (self.last - self.first).days
        return [(self.first + dt.timedelta(days=i)).isoformat() for i in range(n + 1)]


def parse_period(text: str | None, today: dt.date | None = None) -> Period | None:
    """The period ``text`` names, or None if it names none. Empty means today."""
    today = today or dt.date.today()
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    t = re.sub(r"^(?:for|in|during|over|from|on)\s+", "", t).strip()
    if t in ("", "today", "so far", "so far today", "today so far"):
        return Period(today, today, "today")
    if t == "yesterday":
        d = today - dt.timedelta(days=1)
        return Period(d, d, "yesterday")
    if t in ("day before yesterday", "the day before yesterday"):
        d = today - dt.timedelta(days=2)
        return Period(d, d, "the day before yesterday")
    if t == "this week":
        return Period(today - dt.timedelta(days=today.weekday()), today, "this week")
    if t == "last week":
        start = today - dt.timedelta(days=today.weekday() + 7)
        return Period(start, start + dt.timedelta(days=6), "last week")
    if t in ("the last week", "the past week", "past week"):
        return Period(today - dt.timedelta(days=6), today, "in the last 7 days")
    if t == "this month":
        return Period(today.replace(day=1), today, "this month")
    if t == "last month":
        last = today.replace(day=1) - dt.timedelta(days=1)
        return Period(last.replace(day=1), last, "last month")
    m = re.fullmatch(r"(?:the )?(?:last|past) (\d{1,3}) days", t)
    if m:
        n = max(1, min(int(m.group(1)), 366))
        return Period(today - dt.timedelta(days=n - 1), today, f"in the last {n} days")
    m = re.fullmatch(r"(?:last )?(" + "|".join(_WEEKDAYS) + ")", t)
    if m:
        back = (today.weekday() - _WEEKDAYS.index(m.group(1))) % 7
        if t.startswith("last ") and back == 0:
            back = 7
        d = today - dt.timedelta(days=back)
        return Period(d, d, "today" if back == 0 else f"on {m.group(1).title()}")
    try:
        d = dt.date.fromisoformat(t)
    except ValueError:
        return None
    return Period(d, d, "today" if d == today else f"on {d:%A %d %B}".replace(" 0", " "))
