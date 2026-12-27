"""Morning brief: "good morning", "brief me", "what does my day look like?".

One short spoken summary of your day, in this order (each part only when it has something
to say, and only the parts in ``[brief] sections``):

* the day and date ("Good morning. It's Tuesday, 15 December.");
* ``calendar``: today's events from your .ics calendar ([calendar] ics_path);
* ``reminders``: reminders still to come today, and how many have no time;
* ``usage``: yesterday's time on the PC and the apps it went to (app usage tracking);
* ``news``: the top headlines, when internet access is on ([web] enabled).

"Good morning" gives the brief only before noon; later in the day it's just a greeting
(the model answers it). Also ``python -m nandi brief``, and, with ``[brief] at = "08:30"``,
every day at that time as a notification (spoken when voice is running).
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Callable

from ..logging_setup import get_logger
from .base import Tool, ToolResult, function_spec

log = get_logger("nandi.tools.brief")

SECTIONS = ("calendar", "reminders", "usage", "news")

_BRIEF = re.compile(
    r"(?:(?:hey|hi|ok(?:ay)?)\s+nandi[,\s]+)?(?:(?:can|could)\s+you\s+)?(?:please\s+)?"
    r"(?:(?:give|read)\s+me\s+(?:my|the|a)\s+(?:morning\s+|daily\s+)?brief(?:ing)?"
    r"|(?:my|the)\s+(?:morning|daily)\s+brief(?:ing)?"
    r"|morning\s+brief(?:ing)?"
    r"|brief\s+me(?:\s+(?:on|for)\s+(?:today|my\s+day))?"
    r"|what(?:'s|\s+does|\s+is)\s+my\s+day\s+look(?:ing)?\s+like"
    r"|what\s+do(?:es)?\s+(?:my\s+day|today)\s+look\s+like(?:\s+for\s+me)?"
    r"|how\s+(?:does|is)\s+my\s+day\s+looking"
    r"|what(?:'s|\s+is)\s+(?:on\s+)?(?:for\s+)?today(?:\s+for\s+me)?"
    r"|what(?:'s|\s+is)\s+(?:the\s+)?plan\s+for\s+today)"
    r"(?:\s+nandi)?(?:\s+please)?",
    re.IGNORECASE,
)
_GOOD_MORNING = re.compile(
    r"(?:(?:hey|hi|hello|ok(?:ay)?)\s+)?(?:nandi[,\s]+)?(?:good\s+)?morning(?:\s+nandi)?"
    r"(?:[,!.\s]+(?:how\s+are\s+you|what's\s+up))?",
    re.IGNORECASE,
)
_NEXT = re.compile(
    r"(?:what(?:'s| is) (?:coming up |up )?next(?: for me| today)?"
    r"|what do i have next|what(?:'s| is) my next (?:commitment|thing)"
    r"|a(?:b|bhi) (?:kya hai|kya karna hai)|agla kaam kya hai|अब क्या करना है)", re.I)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'")).strip().rstrip("?.!").strip()


def say_time(when: dt.datetime) -> str:
    """"6 pm", "6:30 pm", "10 am" (no leading zero, words the voice reads well)."""
    hour = when.hour % 12 or 12
    suffix = "am" if when.hour < 12 else "pm"
    return f"{hour} {suffix}" if when.minute == 0 else f"{hour}:{when.minute:02d} {suffix}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _greeting(now: dt.datetime) -> str:
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
    return f"Good {part}. It's {now:%A}, {now.day} {now:%B}."


@dataclass
class BriefSettings:
    sections: list[str] = field(default_factory=lambda: list(SECTIONS))
    news_items: int = 3
    at: str = ""          # "08:30" = every day at that time; "" = only when asked

    @classmethod
    def from_config(cls, config) -> "BriefSettings":
        b = config.get("brief", default={}) or {}
        d = cls()
        raw_sections = b["sections"] if "sections" in b and b["sections"] is not None else d.sections
        sections = [str(x).lower() for x in raw_sections if str(x).lower() in SECTIONS]
        return cls(sections=sections, news_items=max(1, int(b.get("news_items", d.news_items))),
                   at=str(b.get("at", "") or "").strip())


class MorningBriefTool(Tool):
    name = "morning_brief"
    description = "A short summary of the user's day."
    confirm_action = None   # read-only
    answers_directly = True  # it's the whole reply: the model doesn't reword it

    def __init__(self, settings: BriefSettings | None = None, *, reminders=None, ics_path: str = "",
                 web=None, usage=None, now: Callable[[], dt.datetime] = dt.datetime.now):
        self.settings = settings or BriefSettings()
        self.reminders = reminders      # ReminderStore
        self.ics_path = ics_path
        self.web = web                  # WebTool (news only when its [web] is on)
        self.usage = usage              # UsageStore
        self.now = now

    def match(self, text: str) -> dict | None:
        t = _clean(text)
        if _NEXT.fullmatch(t.replace("’", "'")):
            return {"next": True}
        if _BRIEF.fullmatch(t):
            return {}
        if _GOOD_MORNING.fullmatch(t) and self.now().hour < 12:
            return {"greeted": True}
        return None

    def functions(self) -> list[dict]:
        return [function_spec(
            "morning_brief",
            "The user's day at a glance: today's calendar, reminders still to come, yesterday's "
            "screen time and any enabled headlines. Use it for the day as a whole.",
            {})]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        return {} if function == "morning_brief" else None

    def describe(self, args: dict) -> str:
        return "give you your morning brief"

    # -- the parts ---------------------------------------------------------------------------
    def _calendar(self, today: dt.date) -> str | None:
        if not self.ics_path:
            return None
        from .calendar_read import events_between
        try:
            events = events_between(self.ics_path, today, today)
        except OSError:
            log.warning("morning brief: calendar file unreadable", extra={"path": self.ics_path})
            return "I couldn't read your calendar today."
        if not events:
            return "Nothing on your calendar today."
        items = []
        for e in events[:5]:
            start = e["start"]
            all_day = e.get("all_day", False)
            title = e.get("summary") or "something"
            if not all_day and start.date() < today:
                items.append(f"{title} continuing from yesterday")
            else:
                items.append(title if all_day else f"{title} at {say_time(start)}")
        more = f", and {len(events) - 5} more" if len(events) > 5 else ""
        n = len(events)
        return f"You have {n} thing{'s' if n != 1 else ''} on your calendar: {_join(items)}{more}."

    def _reminders(self, now: dt.datetime) -> str | None:
        if self.reminders is None:
            return None
        end = dt.datetime.combine(now.date(), dt.time.max).timestamp()
        rows = self.reminders.pending()
        today = [r for r in rows if r["due_ts"] and r["due_ts"] <= end]
        untimed = sum(1 for r in rows if not r["due_ts"])
        parts = []
        if today:
            items = [f"{r['text']} at {say_time(dt.datetime.fromtimestamp(r['due_ts']))}" for r in today[:5]]
            more = f", and {len(today) - 5} more" if len(today) > 5 else ""
            parts.append(f"Reminders today: {_join(items)}{more}.")
        if untimed:
            parts.append(f"{untimed} reminder{'s have' if untimed != 1 else ' has'} no time set.")
        return " ".join(parts) or "No reminders today."

    def _usage(self, today: dt.date) -> str | None:
        if self.usage is None:
            return None
        from .app_usage import say_duration
        yesterday = today - dt.timedelta(days=1)
        totals = [(a, s) for a, _, s in self.usage.totals(yesterday, yesterday) if s >= 60]
        if not totals:
            return None
        total = sum(s for _, s in totals)
        top = [a for a, _ in totals[:2]]
        return f"Yesterday you were on the PC for {say_duration(total)}, mostly {_join(top)}."

    def _news(self) -> str | None:
        web = self.web
        if web is None or not getattr(web, "settings", None) or not web.settings.enabled:
            return None
        try:
            items = web._news_items("")[: self.settings.news_items]
        except Exception:  # noqa: BLE001 - offline, slow, feed changed: the rest still stands
            log.warning("morning brief: no news", exc_info=True)
            return "I couldn't get the news just now."
        if not items:
            return None
        return "In the news: " + " ".join(h.title.rstrip(".") + "." for h in items)

    def _next(self, now: dt.datetime) -> ToolResult:
        """Read only timed commitments. Do not mark reminders fired or infer availability."""
        from .calendar_read import events_between
        today = now.date()
        last = today + dt.timedelta(days=6)
        entries: list[tuple[dt.datetime, str]] = []
        notes = []
        if "calendar" in self.settings.sections and self.ics_path:
            try:
                for event in events_between(self.ics_path, today, last):
                    if event["all_day"]:
                        continue
                    title = event.get("summary") or "Calendar event"
                    if event["start"] <= now < event["end"]:
                        notes.append(f"{title} is in progress.")
                    elif event["start"] >= now:
                        entries.append((event["start"], title))
            except (OSError, ValueError):
                notes.append("I couldn't read your calendar.")
        else:
            notes.append("Calendar isn't connected to this brief.")
        overdue = []
        if "reminders" in self.settings.sections and self.reminders is not None:
            for row in self.reminders.pending():
                if row["due_ts"] is None:
                    continue
                when = dt.datetime.fromtimestamp(row["due_ts"])
                if when < now:
                    overdue.append(row["text"])
                elif when.date() <= last:
                    entries.append((when, row["text"]))
        else:
            notes.append("Reminders aren't connected to this brief.")
        if overdue:
            notes.append(f"Overdue reminder: {overdue[0]}." if len(overdue) == 1
                         else f"You also have {len(overdue)} overdue reminders.")
        entries.sort(key=lambda item: item[0])
        parts = []
        if entries:
            when, title = entries[0]
            day = when.date()
            until = int((when - now).total_seconds() / 60)
            relative = ""
            if until <= 90:
                relative = "due now" if not until else f"in {until} minute{'s' if until != 1 else ''}"
            date = {today: "", today + dt.timedelta(days=1): "tomorrow "}.get(day, when.strftime("%A "))
            parts.append(f"Next up, {title} {date}at {say_time(when)}"
                         + (f", {relative}." if relative else "."))
            if len(entries) > 1 and entries[1][0].replace(second=0, microsecond=0) == when.replace(
                    second=0, microsecond=0):
                parts.append(f"Also at that time, {entries[1][1]}.")
        else:
            parts.append("I found no upcoming timed items for today or the next six days.")
        return ToolResult(True, " ".join(parts + notes), {"next": True})

    def run(self, args: dict) -> ToolResult:
        now = self.now()
        if args.get("next"):
            return self._next(now)
        parts = [_greeting(now)]
        makers = {"calendar": lambda: self._calendar(now.date()),
                  "reminders": lambda: self._reminders(now),
                  "usage": lambda: self._usage(now.date()),
                  "news": self._news}
        included = []
        for name in self.settings.sections:
            try:
                text = makers[name]()
            except Exception:  # noqa: BLE001 - one broken part must not lose the brief
                log.exception("morning brief: %s failed", name)
                text = None
            if text:
                parts.append(text)
                included.append(name)
        return ToolResult(True, " ".join(parts), {"sections": included})


def build_brief(config) -> MorningBriefTool:
    """The brief with its own handles on the stores (the CLI and the daily job)."""
    import sys

    from .reminders import ReminderStore
    from .web import WebSettings, WebTool
    store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/nandi.db")))
    usage = None
    if sys.platform == "win32":
        from ..usage.tracker import UsageSettings, UsageStore
        if UsageSettings.from_config(config).enabled and UsageSettings.db_path(config).exists():
            usage = UsageStore(UsageSettings.db_path(config))
    raw_ics = str(config.get("calendar", "ics_path", default="") or "").strip()
    ics_path = str(config.resolve_path(raw_ics)) if raw_ics else ""
    return MorningBriefTool(BriefSettings.from_config(config), reminders=store,
                            ics_path=ics_path,
                            web=WebTool(WebSettings.from_config(config)), usage=usage)


def close_brief(tool: MorningBriefTool) -> None:
    for store in (tool.reminders, tool.usage):
        if store is not None:
            store.close()


def schedule_brief(config, sched, guard, notify) -> bool:
    """``[brief] at = "HH:MM"``: the brief every day at that time, as a notification (spoken
    when voice is running), from the Nandi process that runs the background jobs."""
    at = BriefSettings.from_config(config).at
    if not at:
        return False
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", at)
    if m is None:
        log.error('bad [brief] at %r: use "HH:MM", e.g. "08:30"', at)
        return False

    def job() -> None:
        tool = build_brief(config)
        try:
            text = tool.run({}).message
        finally:
            close_brief(tool)
        if notify is not None:
            notify("Your morning brief", text, spoken=text)

    sched.cron("morning-brief", f"{int(m.group(2))} {int(m.group(1))} * * *", guard(job))
    return True


def run_brief_cli(config) -> int:
    """``python -m nandi brief``."""
    tool = build_brief(config)
    try:
        print(tool.run({}).message)
    finally:
        close_brief(tool)
    return 0
