"""Session-only routine learning. All inputs are fixed activity codes and two-hour slots."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from ..logging_setup import get_logger
from ..memory.store import ROUTINE_DAYS
from .base import Tool, ToolResult
from .reply_preferences import preferences
from .schedule import say_time

log = get_logger("nandi.tools.routines")

_LABELS = {
    "brief": ("Daily brief", "Daily brief"),
    "focus": ("Priority check", "Priority check"),
    "next": ("Schedule check", "Schedule check"),
    "progress": ("Project progress logged", "Project update"),
}
_COMMANDS = {
    "enable": r"(?:(?:start|enable|resume|turn on) routine learning|start learning my routines?"
              r"|learn my routines?|routine learning (?:shuru|on) karo)",
    "pause": r"(?:(?:pause|stop|disable|turn off) routine learning|stop learning my routines?"
             r"|routine learning (?:band|pause) karo)",
    "forget": r"(?:(?:forget|delete|clear) (?:all )?(?:my )?(?:learned )?routines?|meri routine bhool jao)",
    "review": r"(?:(?:show|review) (?:me )?my (?:learned )?routines?|what have you learned about my routines?"
              r"|what(?:'s| is) my routine|routine learning status|is routine learning (?:on|enabled)"
              r"|meri routine dikhao)",
    "work": r"(?:when do i usually (?:work|log project progress|update my projects)"
            r"|what(?:'s| is) my usual work time|main aam taur par kab kaam karta hoon)",
    "now": r"(?:what do i usually do (?:now|at this time|around this time)|abhi meri routine kya hai)",
}
_CHANGED = "Your routine settings changed while I was waiting. Please ask again."


def observe(memory, tool: str, args: dict, session: str) -> None:
    """Called only after successful commands. Model briefs have no trusted session."""
    if tool == "morning_brief" and args.get("session") == session and not args.get("unfinished"):
        activity = "focus" if args.get("focus") else "next" if args.get("next") else "brief"
    elif tool == "projects" and args.get("op") in {"progress", "complete"}:
        activity = "progress"
    else:
        return
    try:
        memory.observe_routine(session, activity, datetime.now())
    except sqlite3.Error:
        # Never turn a committed project update into a reported failure.
        log.warning("Could not record routine observation")


def _window(slot: int) -> str:
    start = datetime(2000, 1, 1, slot * 2)
    end = start.replace(hour=(start.hour + 2) % 24)
    return f"{say_time(start)} to {say_time(end)}"


def _pattern(rows, activity):
    """One vote per day. A tie or a noisy plurality does not establish a pattern."""
    samples = [r for r in rows if r["activity"] == activity]
    total = sum(r["days"] for r in samples)
    if not total:
        return None, 0, 0
    best = max(samples, key=lambda r: r["days"])
    count = best["days"]
    slot = best["slot"] if count >= 3 and count * 2 > total else None
    return slot, count, total


def project_hint(memory, session, now, mixed):
    """Include evidence only when an active task lines up with a learned progress window."""
    try:
        rows = memory.routine_counts(session, now.date())
    except sqlite3.Error:
        return ""
    slot, count, total = _pattern(rows, "progress")
    if slot is None or slot != now.hour // 2:
        return ""
    if mixed:
        return f"{total} mein se {count} din aapne isi time par project update diya tha."
    return f"You logged project progress around this time on {count} of {total} days with updates."


class RoutinesTool(Tool):
    name = "routines"
    description = "Control or review local routine learning for this session."
    answers_directly = True

    def __init__(self, config, memory):
        self.config = config
        self.memory = memory

    def match(self, text):
        t = " ".join(text.lower().split()).rstrip(".?!").removesuffix(" please")
        t = re.sub(r"^(?:(?:hey |hi )?nandi[ ,]+)?(?:please )?", "", t)
        for op, pattern in _COMMANDS.items():
            if re.fullmatch(pattern, t):
                return {"op": op, "mixed": t.startswith(("meri ", "main ", "abhi ")) or t.endswith(" karo")}
        return None

    def confirm_action_for(self, args):
        return None if args["op"] in {"review", "work", "now"} else "routine_change"

    def validate(self, args):
        if self.confirm_action_for(args):
            _, revision = self.memory.routine_settings(args["session"])
            if args.setdefault("revision", revision) != revision:
                return ToolResult(False, _CHANGED)
        return None

    def describe(self, args):
        return {
            "enable": f"learn routines in this session using {ROUTINE_DAYS} days of local dates and two-hour "
                      "windows for briefs, priority checks, schedule checks and project updates",
            "pause": "stop collecting and using routines in this session but keep recent observations for review",
            "forget": "erase this session's routine observations and turn off routine learning",
        }[args["op"]]

    def run(self, args):
        session, op = args["session"], args["op"]
        profile = preferences(self.config, self.memory.reply_preferences(session))
        mixed = profile["language"] == "hinglish" or (profile["language"] == "auto" and args.get("mixed"))
        if self.confirm_action_for(args):
            if not self.memory.change_routines(session, args["revision"], op):
                return ToolResult(False, _CHANGED)
            message = {
                "enable": ("Routine learning is on for this session.", "Routine learning shuru ho gayi."),
                "pause": ("Routine learning is paused. You can still review saved observations.",
                          "Routine learning band hai. Purane observations abhi dekh sakte hain."),
                "forget": ("Routine observations erased. Learning is off.",
                           "Routine data delete ho gaya. Learning band hai."),
            }[op]
            return ToolResult(True, message[bool(mixed)])

        enabled, _ = self.memory.routine_settings(session)
        now = datetime.now()
        rows = self.memory.routine_counts(session, now.date(), review=True)
        if not enabled and not rows:
            return ToolResult(True, "Routine learning band hai. Koi data nahi hai." if mixed else
                              "Routine learning is off. No observations saved.")
        status = "on" if enabled else "paused"
        parts = [f"Routine learning {status} hai. Pichhle {ROUTINE_DAYS} din." if mixed else
                 f"Routine learning is {status}. Last {ROUTINE_DAYS} days."]
        for activity in (["progress"] if op == "work" else _LABELS):
            slot, count, total = _pattern(rows, activity)
            if op == "now" and slot != now.hour // 2:
                continue
            label = _LABELS[activity][bool(mixed)]
            if slot is not None:
                parts.append(f"{label}, {total} mein se {count} din, {_window(slot)}." if mixed else
                             f"{label}, {_window(slot)} on {count} of {total} recorded days.")
            elif total or op == "work":
                parts.append(f"{label}, {total} din. Abhi koi fixed pattern nahi hai." if mixed else
                             f"{label}, {total} recorded day{'s' if total != 1 else ''}. No clear pattern yet.")
        if op == "now" and len(parts) == 1:
            parts.append("Abhi ke liye koi clear pattern nahi mila." if mixed else
                         "I haven't seen a clear routine for this time of day.")
        elif not rows or op == "work" and _pattern(rows, "progress")[0] is None:
            parts.append("Kam se kam 3 alag din chahiye." if mixed else
                         "A pattern needs at least three separate days and a majority in one time window.")
        if op == "work":
            parts.append("Yeh update ka time hai, kaam ki duration nahi." if mixed else
                         "These times reflect when you logged updates. I don't track hours worked.")
        return ToolResult(True, " ".join(parts))
