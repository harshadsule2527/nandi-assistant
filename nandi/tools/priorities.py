"""Local, read-only priorities from an agenda snapshot and explicitly saved tasks."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .schedule import first_conflict, say_time


_ATTENTION = re.compile(
    r"(?:what needs my attention|what should i (?:focus on|prioriti[sz]e|do first)"
    r"|what(?:'s| is) my (?:top )?priority|what are my priorities)(?: now| today| right now| next)?"
    r"|aaj (?:pehle kya kar(?:u|un|oon)|kya priority hai|kis par focus kar(?:u|un|oon))", re.I)
_UNFINISHED = re.compile(
    r"what(?:'s| is) (?:still )?(?:unfinished|pending)|what (?:work|tasks?) (?:is|are) (?:still )?(?:pending|unfinished)"
    r"|(?:show|list) (?:my )?(?:unfinished|open) (?:project )?tasks"
    r"|(?:mera )?kya (?:kaam )?(?:baaki|baki|pending) hai", re.I)


def match_priority(text: str) -> dict | None:
    text = re.sub(r"^(?:(?:hey |hi )?nandi[ ,]+)?(?:please )?", "", text, flags=re.I)
    text = text.lower().removesuffix(" please")
    for key, pattern in (("focus", _ATTENTION), ("unfinished", _UNFINISHED)):
        if pattern.fullmatch(text):
            return {key: True, "mixed": text.startswith(("aaj ", "kya ", "mera "))}
    return None


@dataclass
class Agenda:
    now: datetime
    events: list[dict] = field(default_factory=list)
    reminders: list = field(default_factory=list)
    calendar_error: str = ""
    reminder_error: str = ""

    @classmethod
    def read(cls, now, sections, ics_path, reminders, *, strict=False):
        from .calendar_read import events_between

        agenda = cls(now)
        if "calendar" in sections and ics_path:
            try:
                agenda.events = events_between(ics_path, now.date(), now.date(), strict=strict)
            except (OSError, ValueError, OverflowError):
                agenda.calendar_error = "I couldn't read your calendar today."
        else:
            agenda.calendar_error = "Calendar isn't connected to this brief."
        if "reminders" in sections and reminders is not None:
            try:
                agenda.reminders = reminders.pending()
            except (OSError, sqlite3.Error):
                agenda.reminder_error = "I couldn't read your reminders."
        else:
            agenda.reminder_error = "Reminders aren't connected to this brief."
        return agenda

    def ongoing(self):
        return next((e for e in self.events if not e["all_day"] and e["start"] <= self.now < e["end"]), None)

    def timed(self):
        upcoming = [(e["start"], e.get("summary") or "Calendar event") for e in self.events
                    if not e["all_day"] and (e["start"] > self.now or e["start"] == self.now == e["end"])]
        for row in self.reminders:
            if row["due_ts"] is not None:
                due = datetime.fromtimestamp(row["due_ts"])
                if due.date() == self.now.date() and due >= self.now:
                    upcoming.append((due, row["text"]))
        return sorted(upcoming, key=lambda item: item[0])

    def overdue(self):
        return [r for r in self.reminders if r["due_ts"] is not None and r["due_ts"] < self.now.timestamp()]


def open_tasks(memory, session, *, active_only=False):
    """Preserve the user's task order. Other projects are for explicit rollups only."""
    _, active, projects = memory.project_state(session)
    for key in sorted(projects, key=lambda k: k != active):
        if active_only and key != active:
            continue
        project = projects[key]
        for task in project["tasks"]:
            if not task["done"]:
                yield project["name"], task["text"]


def unfinished(memory, session, mixed):
    tasks = list(open_tasks(memory, session))
    if not tasks:
        return "Koi project task baaki nahi hai." if mixed else "No unfinished project tasks in this session."
    n = len(tasks)
    lead = f"{n} open project task{'s' if n != 1 else ''}."
    if mixed:
        lead = "1 project task baaki hai." if n == 1 else f"{n} project tasks baaki hain."
    items = [f"{name} — {text.rstrip('.')}." for name, text in tasks[:5]]
    if n > 5:
        items.append(f"Aur {n - 5} baaki hain." if mixed else f"Plus {n - 5} more.")
    return " ".join([lead, *items])


def priority(agenda: Agenda, task: tuple[str, str] | None, mixed=False, *, brief=False,
             routine_hint: str = "", work: str = "") -> str:
    """One recommendation. Never infer free time, deadlines or completion from task text."""
    now = agenda.now
    ongoing = agenda.ongoing()
    timed = agenda.timed()
    overdue = agenda.overdue()
    conflict = first_conflict(agenda.events, after=now)
    soon = bool(timed and timed[0][0] <= now + timedelta(minutes=15))
    untimed = next((r["text"] for r in agenda.reminders if r["due_ts"] is None), None)
    task_line = work
    if task and not work:
        name, text = task
        task_line = (f"{name} ka agla task hai {text.rstrip('.')}." if mixed else
                     f"Next on {name}, {text.rstrip('.')}.")
    notes = []
    if ongoing:
        name = ongoing.get("summary") or "Calendar event"
        end = say_time(ongoing["end"])
        if ongoing["end"].date() != now.date():
            end = f"{ongoing['end']:%A} {end}"
        lead = f"{name} abhi chal raha hai, {end} tak." if mixed else f"{name} is in progress until {end}."
        if soon and not brief:
            when, title = timed[0]
            notes.append(f"{title} bhi {say_time(when)} par hai." if mixed else
                         f"Coming up, {title} at {say_time(when)}.")
    elif soon:
        when, title = timed[0]
        lead = (f"Pehle {title}, {say_time(when)} par." if mixed else
                f"First up, {title} at {say_time(when)}.")
    elif overdue:
        title = overdue[0]["text"]
        lead = f"Pehle overdue reminder dekho, {title}." if mixed else f"Check the overdue reminder for {title}."
    elif conflict:
        lead = "Pehle calendar ka overlap dekho." if mixed else "Check the calendar overlap first."
    elif task_line:
        lead = task_line
        if routine_hint:
            notes.append(routine_hint)
        if timed and not (agenda.calendar_error or agenda.reminder_error):
            when, title = timed[0]
            minutes = min(25, int((when - now).total_seconds() // 60) - 5)
            notes.append(f"{title} se pehle {minutes} minute try karo." if mixed else
                         f"Try {minutes} minutes before {title} at {say_time(when)}.")
    elif brief:
        return ""
    elif timed:
        when, title = timed[0]
        lead = f"Agla hai {title}, {say_time(when)} par." if mixed else f"Next up, {title} at {say_time(when)}."
    elif untimed:
        lead = (f"Is reminder ka time set nahi hai, {untimed}." if mixed else
                f"One reminder has no time set, {untimed}.")
    else:
        lead = ("Aaj ke liye koi clear priority nahi mili." if mixed else
                "I found no clear priority for today in the available items.")
    if not brief:
        if conflict:
            notes.append(conflict)
        if soon and len(timed) > 1 and timed[1][0] == timed[0][0]:
            notes.append(f"Also at {say_time(timed[1][0])}, {timed[1][1]}.")
        if overdue and (soon or ongoing):
            notes.append(f"Also overdue, {overdue[0]['text']}.")
    if task_line and lead != task_line and not work:
        notes.append(task_line)
    if not brief:
        if agenda.calendar_error:
            notes.append("Calendar ka data nahi mila." if mixed else agenda.calendar_error)
        if agenda.reminder_error:
            notes.append("Reminders ka data nahi mila." if mixed else agenda.reminder_error)
    return " ".join([lead, *notes])
