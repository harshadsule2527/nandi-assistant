"""Morning brief: "good morning", "brief me", "what does my day look like?".

One short spoken summary of your day, in this order (each part only when it has something
to say, and only the parts in ``[brief] sections``):

* the day and date ("Good morning. It's Tuesday, 15 December.");
* ``focus``: a local priority and the next active task, only on a personal request;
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
from .priorities import Agenda, match_priority, open_tasks, priority, unfinished
from .reply_preferences import preferences
from .routines import project_hint
from .schedule import first_conflict, say_time

log = get_logger("nandi.tools.brief")

SECTIONS = ("focus", "calendar", "reminders", "usage", "news")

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
    check_in_at: str = ""

    @classmethod
    def from_config(cls, config) -> "BriefSettings":
        b = config.get("brief", default={}) or {}
        d = cls()
        raw_sections = b["sections"] if "sections" in b and b["sections"] is not None else d.sections
        sections = [str(x).lower() for x in raw_sections if str(x).lower() in SECTIONS]
        return cls(sections=sections, news_items=max(1, int(b.get("news_items", d.news_items))),
                   at=str(b.get("at", "") or "").strip(),
                   check_in_at=str(b.get("check_in_at", "") or "").strip())


class MorningBriefTool(Tool):
    name = "morning_brief"
    description = "A short summary of the user's day."
    confirm_action = None   # read-only
    answers_directly = True  # it's the whole reply: the model doesn't reword it

    def __init__(self, settings: BriefSettings | None = None, *, reminders=None, ics_path: str = "",
                 web=None, usage=None, now: Callable[[], dt.datetime] = dt.datetime.now,
                 memory=None, config=None):
        self.memory = memory
        self.config = config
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
        return match_priority(t)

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
    def _calendar(self, agenda: Agenda) -> str | None:
        if not self.ics_path:
            return None
        if agenda.calendar_error:
            return agenda.calendar_error
        today = agenda.now.date()
        events = agenda.events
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
        summary = f"You have {n} thing{'s' if n != 1 else ''} on your calendar: {_join(items)}{more}."
        conflict = first_conflict(events, after=agenda.now)
        return summary + (" " + conflict if conflict else "")

    def _reminders(self, agenda: Agenda) -> str | None:
        if self.reminders is None:
            return None
        if agenda.reminder_error:
            return agenda.reminder_error
        now = agenda.now
        end = dt.datetime.combine(now.date(), dt.time.max).timestamp()
        rows = agenda.reminders
        today = [r for r in rows if r["due_ts"] is not None and now.timestamp() <= r["due_ts"] <= end]
        untimed = sum(1 for r in rows if r["due_ts"] is None)
        parts = []
        if overdue := agenda.overdue():
            parts.append(f"Overdue reminders: {_join([r['text'] for r in overdue[:5]])}.")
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
                events = events_between(self.ics_path, today, last)
                if conflict := first_conflict([e for e in events if e["start"].date() <= today], after=now):
                    notes.append(conflict)
                for event in events:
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
        # Only a direct user request or the CLI supplies a trusted session.
        # Model calls and scheduled notifications never receive project details.
        session = args.get("session")
        personal = self.memory is not None and session is not None
        profile = preferences(self.config, self.memory.reply_preferences(session)) if personal else {}
        language = profile.get("language", "auto")
        mixed = language == "hinglish" or (language == "auto" and args.get("mixed", False))
        if args.get("unfinished"):
            if not personal:
                return ToolResult(False, "Project memory isn't available.")
            return ToolResult(True, unfinished(self.memory, session, mixed))
        agenda = Agenda.read(now, self.settings.sections, self.ics_path, self.reminders)

        def focus():
            if not personal or profile["suggestions"] == "requested" and not args.get("focus"):
                return ""
            from .work_context import work_line
            snap = self.memory.work_snapshot(session)
            work = ""
            if snap.state and snap.state.get("project", snap.active) == snap.active:
                if args.get("focus"):
                    work = work_line(snap, mixed)
                elif snap.state["phase"] != "active":
                    work = 'Aapka kaam pause hai.' if mixed else 'You have a paused focus session.'
                elif "topic" in snap.state:
                    work = 'Focus session chal raha hai.' if mixed else 'You have an active focus session.'
            task = None if work else next(open_tasks(self.memory, session, active_only=True), None)
            if args.get("focus") and not task and not work:
                from .personal_memory import personal_focus
                work = personal_focus(self.memory, session, mixed)
            hint = ""
            if task and profile["suggestions"] != "requested":
                hint = project_hint(self.memory, session, now, mixed)
            return priority(agenda, task, mixed, brief=not args.get("focus"), routine_hint=hint, work=work)

        if args.get("focus"):
            return ToolResult(True, focus() if personal else priority(agenda, None, mixed))
        parts = [_greeting(now)]
        makers = {"focus": focus,
                  "calendar": lambda: self._calendar(agenda),
                  "reminders": lambda: self._reminders(agenda),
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


def build_brief(config, *, personal=False) -> MorningBriefTool:
    """The brief with its own handles on the stores (the CLI and the daily job)."""
    import sys

    from .reminders import ReminderStore
    from .web import WebSettings, WebTool
    from ..memory import MemoryStore
    path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
    store = ReminderStore(path)
    usage = None
    if sys.platform == "win32":
        from ..usage.tracker import UsageSettings, UsageStore
        if UsageSettings.from_config(config).enabled and UsageSettings.db_path(config).exists():
            usage = UsageStore(UsageSettings.db_path(config))
    raw_ics = str(config.get("calendar", "ics_path", default="") or "").strip()
    ics_path = str(config.resolve_path(raw_ics)) if raw_ics else ""
    return MorningBriefTool(BriefSettings.from_config(config), reminders=store,
                            ics_path=ics_path, config=config, memory=MemoryStore(path) if personal else None,
                            web=WebTool(WebSettings.from_config(config)), usage=usage)


def close_brief(tool: MorningBriefTool) -> None:
    for store in (tool.reminders, tool.usage, tool.memory):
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


def schedule_check_in(config, sched, guard, notify, *, now=dt.datetime.now) -> bool:
    """One optional, generic prompt at a chosen local time. Never read news or app usage."""
    settings = BriefSettings.from_config(config)
    at = settings.check_in_at
    if not at or notify is None or "focus" not in settings.sections:
        return False
    if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", at):
        log.error('bad [brief] check_in_at: use "HH:MM"')
        return False
    hour, minute = map(int, at.split(":"))

    def job():
        from contextlib import closing
        from ..memory import MemoryStore
        from .reminders import ReminderStore

        stamp = now()
        if (stamp.hour, stamp.minute) != (hour, minute):
            return  # A late job after sleep shouldn't interrupt the user.
        session = config.get("app", "default_session", default="default")
        path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
        with closing(MemoryStore(path)) as memory:
            profile = preferences(config, memory.reply_preferences(session))
            if profile["suggestions"] == "requested":
                return
            raw = str(config.get("calendar", "ics_path", default="") or "").strip()
            calendar = str(config.resolve_path(raw)) if raw else ""
            with closing(ReminderStore(path)) as reminders:
                agenda = Agenda.read(stamp, settings.sections, calendar, reminders)
            if agenda.ongoing() or (calendar and "calendar" in settings.sections and agenda.calendar_error):
                return
            task = next(open_tasks(memory, session, active_only=True), None)
            if not priority(agenda, task, brief=True):
                return
            if not memory.claim_check_in(session, stamp.date().isoformat()):
                return
        prompt = ('Poochho, "Aaj pehle kya karun?"' if profile["language"] == "hinglish" else
                  'Ask me, "What needs my attention?"')
        notify("Nandi check-in", prompt, spoken=prompt)

    sched.cron("daily-check-in", f"{minute} {hour} * * *", guard(job))
    return True


def run_brief_cli(config, *, session=None, focus=False, unfinished=False) -> int:
    """``python -m nandi brief``."""
    tool = build_brief(config, personal=True)
    try:
        session = session or config.get("app", "default_session", default="default")
        result = tool.run({"session": session, "focus": focus, "unfinished": unfinished})
        print(result.message)
        return 0 if result.ok else 1
    finally:
        close_brief(tool)
