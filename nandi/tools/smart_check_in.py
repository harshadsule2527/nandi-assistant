"""Opt-in, once-daily prompts. Only an explicit request can read the details aloud."""

from __future__ import annotations

import re
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta

from .base import Tool, ToolResult
from .morning_brief import BriefSettings
from .priorities import Agenda
from .reply_preferences import preferences
from .schedule import first_conflict, say_time


_COMMANDS = {
    "personal_on": r"(?:enable|start|turn on) (?:personal check ins?|proactive assistance)"
                   r"|personal check ins? shuru karo",
    "personal_off": r"(?:disable|stop|turn off|forget) (?:personal check ins?|proactive assistance)"
                    r"|personal check ins? band karo",
    "personal_status": r"(?:show (?:my )?|are )?(?:personal check ins?|proactive assistance)(?: status| on| enabled)?",
    "next": r"what(?:'s| is) my personal next step|show my personal next step|mera agla personal step kya hai",
    "text_only": r"(?:make|keep) (?:my )?check ins? text only|turn off spoken check ins?",
    "spoken": r"turn on spoken check ins?|read check ins? aloud",
    "resume": r"resume (?:my )?(?:personal |smart )?check ins?",
    "stop_all": r"(?:disable|stop|turn off) (?:all )?check ins?",
    "enable": r"(?:enable|start|turn on) (?:smart|proactive) check ins?|smart check ins? shuru karo",
    "disable": r"(?:disable|stop|turn off|forget) (?:smart|proactive) check ins?|smart check ins? band karo",
    "status": r"(?:show (?:my )?|are )?(?:smart|proactive) check ins?(?: status| on| enabled)?",
    "skip": r"(?:skip|mute|pause) (?:smart |personal |proactive )?check ins? (?:for )?today|aaj smart check in mat karo",
    "bad": r"(?:that (?:was|is) a )?bad time for (?:a |that |the )?(?:smart )?check ins?"
           r"|(?:that |the )?check in (?:was|came at) a bad time",
    "why": r"why did you check in(?: today)?|why (?:that|the) (?:smart )?check in",
    "review": r"(?:show|read|review) (?:my )?(?:reminder )?follow ups?|what (?:should|do) i (?:need to )?"
              r"follow up on|reminder follow ups? dikhao",
}
_CHANGED = "Your check-in settings or the day changed. Please ask again."
_OFF = 'Smart check-ins are off. Say "enable smart check-ins" to turn them on.'
_PERSONAL_OFF = 'Personal check-ins are off. Say "enable personal check-ins" to turn them on.'
_REASONS = {
    "prepare": "a timed item was coming up within half an hour",
    "commitment": "you had an open personal commitment",
    "goal": "you had an open personal goal and no known timed item within 30 minutes",
    "soon": "a timed commitment was coming up",
    "overdue": "a pending reminder was overdue",
    "conflict": "two calendar events overlapped",
    "review": "a recent reminder had no recorded completion",
    "paused": "you had a paused focus session",
    "task": "your active project had an open task",
}
_ASK = {
    "prepare": ("What's next?", "Agla kaam kya hai?"),
    "goal": ("What's my personal next step?", "Mera agla personal step kya hai?"),
    "commitment": ("What's my personal next step?", "Mera agla personal step kya hai?"),
    "review": ("Show my reminder follow-ups", "Reminder follow ups dikhao"),
    "paused": ("What was I working on?", "Main kya kar raha tha?"),
}


def _prompt(reason, mixed):
    question = _ASK.get(reason, ("What needs my attention?", "Aaj pehle kya karun?"))[int(mixed)]
    if mixed:
        intro = {
            "prepare": "Agle aadhe ghante mein kuch scheduled hai. Taiyari kar lo.",
            "commitment": "Ek commitment abhi baaki hai.",
            "goal": "Agar waqt hai, apne goal ko das minute do.",
        }.get(reason, "Jab waqt mile,")
        return f'{intro} poochho, "{question}"'
    lead = {
        "prepare": "Something is coming up within half an hour. Consider getting ready now.",
        "commitment": "You have an open commitment. Is now a good time to follow up?",
        "goal": "If you have ten minutes, try one small step toward a goal.",
        "soon": "Something's coming up soon.",
        "overdue": "Something may need your attention.",
        "conflict": "It's worth checking your schedule.",
        "review": "There's a reminder you might want to review.",
        "paused": "I saved your place.",
        "task": "I have a next step for you.",
    }[reason]
    return f'{lead} Ask me, "{question}"'


def _snoozed(state, now):
    return state.get("snooze_until", 0) > now.timestamp()


def _hours(config, settings):
    start = config.get("brief", "smart_start_hour", default=9)
    end = config.get("brief", "smart_end_hour", default=19)
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= 24:
        return None
    if "focus" not in settings.sections:
        return None
    fixed = settings.check_in_at
    if fixed:
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", fixed):
            return None
        hour, minute = map(int, fixed.split(":"))
        if hour * 60 + minute >= end * 60 - 1:
            return None  # No minute left for smart prompts after the fixed prompt.
    return start, end


def _feedback(state, now):
    cutoff = (now.date() - timedelta(days=27)).isoformat()
    return {day: slot for day, slot in state.get("feedback", {}).items()
            if cutoff <= day <= now.date().isoformat()}


def _quiet_slots(state, now):
    # One vote per date, only in response to an actual smart prompt.
    counts = Counter(_feedback(state, now).values())
    return sorted(slot for slot, count in counts.items() if count >= 2)


class SmartCheckInTool(Tool):
    name = "smart_check_in"
    description = "Review recent reminders or manage private, adaptive daily check-ins."
    answers_directly = True

    def __init__(self, config, memory, brief):
        self.config = config
        self.memory = memory
        self.brief = brief

    def match(self, text):
        text = " ".join(text.lower().split()).rstrip(".?!")
        text = re.sub(r"^(?:(?:hey |hi )?nandi[ ,]+)?(?:please )?", "", text)
        text = re.sub(r"\b(check|follow)[ -]?(in|up)(s?)\b", r"\1 \2\3", text)
        if m := re.fullmatch(r"(?:snooze|pause|mute) (?:personal |smart )?check ins? for "
                             r"(\d{1,4}|one|two|an?) (minutes?|hours?)", text):
            count = int(m[1]) if m[1].isdigit() else (2 if m[1] == "two" else 1)
            return {"op": "snooze", "minutes": count * (60 if m[2].startswith("hour") else 1),
                    "mixed": False}
        for op, pattern in _COMMANDS.items():
            if re.fullmatch(pattern, text):
                return {"op": op, "mixed": text.endswith((" karo", " dikhao", " kya hai"))}
        return None

    def confirm_action_for(self, args):
        return None if args["op"] in {"status", "personal_status", "why", "review", "next"} else "check_in_change"

    def validate(self, args):
        op, session = args["op"], args["session"]
        if session != self.config.get("app", "default_session", default="default"):
            return ToolResult(False, "Use the default session for check-ins and reminder follow-ups.")
        if not self.confirm_action_for(args):
            return None
        revision, state = self.memory.smart_check_in(session)
        now = self.brief.now()
        day = now.date().isoformat()
        if args.setdefault("revision", revision) != revision or args.setdefault("day", day) != day:
            return ToolResult(False, _CHANGED)
        if op in {"enable", "personal_on"}:
            if op == "enable" and state.get("enabled"):
                return ToolResult(False, "Smart check-ins are already on.")
            if op == "personal_on" and state.get("personal"):
                return ToolResult(False, "Personal check-ins are already on.")
            if not _hours(self.config, self.brief.settings):
                return ToolResult(False, "Check the smart hours, fixed check-in time and focus section in your brief settings.")
        elif op == "personal_off" and not state.get("personal"):
            return ToolResult(False, _PERSONAL_OFF)
        elif op == "disable" and not state.get("enabled"):
            return ToolResult(False, _OFF)
        elif not state:
            return ToolResult(False, "Smart and personal check-ins are off.")
        elif op == "snooze" and not 5 <= args["minutes"] <= 1440:
            return ToolResult(False, "Snooze check-ins for 5 minutes to 24 hours.")
        elif op == "resume" and state.get("skip") != day and not _snoozed(state, now):
            return ToolResult(False, "Check-ins aren't paused.")
        elif op == "bad":
            if state.get("day") != day:
                return ToolResult(False, "I haven't sent a smart or personal check-in today.")
            if day in state.get("feedback", {}):
                return ToolResult(False, "I've already recorded that feedback today.")
        args["both"] = bool(state.get("personal") and state.get("enabled"))
        return None

    def describe(self, args):
        if args["op"] == "snooze":
            return f'pause smart and personal check-ins for {args["minutes"]} minutes'
        return {
            "personal_on": "check for open commitments, goals and upcoming scheduled items locally for "
                           "one daily check-in shared with smart check-ins, which may be spoken without names or notes",
            "personal_off": ("turn off personal check-ins and leave smart check-ins on" if args["both"] else
                             "turn off personal check-ins and clear their timing feedback"),
            "stop_all": "turn off smart and personal check-ins and clear their timing feedback",
            "text_only": "stop speech and the Nandi beep for smart and personal check-ins",
            "spoken": "allow smart and personal check-ins to be spoken aloud",
            "resume": "cancel the temporary pause for smart and personal check-ins",
            "enable": "allow one smart check-in a day, which may be spoken, and remember timing feedback locally",
            "disable": ("turn off smart check-ins and leave personal check-ins on" if args["both"] else
                        "turn off smart check-ins and erase their timing feedback"),
            "bad": "remember today's check-in time as inconvenient",
            "skip": "silence smart and personal check-ins for the rest of today",
        }[args["op"]]

    def _review(self, now, mixed):
        if "reminders" not in self.brief.settings.sections or self.brief.reminders is None:
            return ToolResult(False, "Reminders aren't connected to your brief.")
        rows = self.brief.reminders.awaiting_review(now.timestamp())
        if not rows:
            return ToolResult(True, "Koi recent follow-up nahi hai." if mixed else
                              "No one-time reminders from 30 minutes to 24 hours ago need review.")
        intro = ("In reminders ka completion record nahi mila." if mixed else
                 "These reminders went off recently. I don't know if you finished them.")
        items = [f'Reminder {row["id"]}, {row["text"].rstrip(".")}.' for row in rows]
        return ToolResult(True, " ".join([intro, *items]))

    def run(self, args):
        session, op = args["session"], args["op"]
        now = self.brief.now()
        day = now.date().isoformat()
        profile = preferences(self.config, self.memory.reply_preferences(session))
        mixed = profile["language"] == "hinglish" or (profile["language"] == "auto" and args["mixed"])
        if op == "review":
            return self._review(now, mixed)
        revision, state = self.memory.smart_check_in(session)
        if op == "next":
            from .personal_memory import personal_focus
            goal = state.get("day") == day and state.get("reason") == "goal"
            step = personal_focus(self.memory, session, mixed, check_in_kind="goal" if goal else "commitment")
            return ToolResult(True, step or ("Koi personal commitment ya goal baaki nahi hai." if mixed else
                                            "You have no open personal commitments or goals."))
        if op == "why":
            if state.get("day") != day:
                return ToolResult(True, "I haven't sent a smart or personal check-in today.")
            reason = state["reason"]
            return ToolResult(True, f"I checked in because {_REASONS[reason]}.")
        if op in {"status", "personal_status"}:
            personal = op == "personal_status"
            label = "Personal" if personal else "Smart"
            if not state.get("personal" if personal else "enabled"):
                return ToolResult(True, _PERSONAL_OFF if personal else _OFF)
            hours = _hours(self.config, self.brief.settings)
            if not hours:
                return ToolResult(True, f"{label} check-ins are on but blocked by the brief settings.")
            parts = [f"{label} check-ins are on, at most once a day from {hours[0]}:00 to {hours[1]}:00."]
            parts.append("Text only." if state.get("text_only") else "Speech is allowed.")
            if state.get("enabled") and state.get("personal"):
                parts.append("Smart and personal check-ins share one daily prompt.")
            if profile["suggestions"] == "requested":
                parts.append("Your advice-only-on-request setting keeps them silent.")
            if state.get("skip") == day:
                parts.append("Muted for today.")
            if _snoozed(state, now):
                until = datetime.fromtimestamp(state["snooze_until"])
                when = "tomorrow " if until.date() > now.date() else ""
                parts.append(f"Paused until {when}{say_time(until)}.")
            if state.get("day") == day:
                parts.append("Already checked in today.")
            for slot in _quiet_slots(state, now):
                parts.append(f"Your feedback mutes {slot * 2}:00 to {slot * 2 + 2}:00.")
            return ToolResult(True, " ".join(parts))
        if revision != args["revision"] or day != args["day"]:
            return ToolResult(False, _CHANGED)
        if op in {"enable", "personal_on"}:
            state["enabled" if op == "enable" else "personal"] = True
            label = "Smart" if op == "enable" else "Personal"
            reply = f'{label} check-ins are on. Say "skip check-ins today" for a quiet day.'
            if profile["suggestions"] == "requested":
                reply += " Your advice-only-on-request setting keeps them silent."
        elif op in {"disable", "personal_off", "stop_all"}:
            if op == "stop_all" or not args["both"]:
                state = {}
                label = {"disable": "Smart", "personal_off": "Personal", "stop_all": "Smart and personal"}[op]
                reply = f"{label} check-ins are off. Timing feedback cleared."
            elif op == "personal_off":
                state.pop("personal")
                if state.get("reason") in {"commitment", "goal", "prepare"}:
                    for key in ("reason", "day", "slot"):
                        state.pop(key, None)
                reply = "Personal check-ins are off. Smart check-ins are still on."
            else:
                state.pop("enabled")
                reply = "Smart check-ins are off. Personal check-ins are still on."
        elif op == "snooze":
            state["snooze_until"] = now.timestamp() + args["minutes"] * 60
            reply = f'Check-ins paused for {args["minutes"]} minutes. Reminder alerts are unchanged.'
        elif op == "resume":
            state.pop("skip", None)
            state.pop("snooze_until", None)
            reply = "Pause cancelled. The regular hours and daily limit still apply."
        elif op in {"text_only", "spoken"}:
            state["text_only"] = op == "text_only"
            reply = "Check-ins are text only." if state["text_only"] else "Spoken check-ins are on."
        elif op == "skip":
            state["skip"] = day
            reply = "Smart and personal check-ins are quiet for today. Scheduled notifications are unchanged."
        elif op == "bad":
            state["feedback"] = {**_feedback(state, now), day: state["slot"]}
            reply = ("I'll avoid that two-hour window while this pattern holds."
                     if state["slot"] in _quiet_slots(state, now) else
                     "I'll avoid that two-hour window if you flag it on two days within four weeks.")
        else:
            return ToolResult(False, "Unknown check-in setting.")
        if not self.memory.save_smart_check_in(session, revision, state):
            return ToolResult(False, _CHANGED)
        return ToolResult(True, reply)


def _reason(agenda, snap, reminders, smart, personal, distance):
    """Return one reason code, never the text behind it."""
    if distance <= timedelta(minutes=15):
        return "soon"
    if agenda.overdue():
        return "overdue"
    if first_conflict(agenda.events, after=agenda.now):
        return "conflict"
    if personal and distance <= timedelta(minutes=30):
        return "prepare"
    if not smart:
        return None
    if reminders and reminders.awaiting_review(agenda.now.timestamp()):
        return "review"
    if snap.state and snap.state.get("project", snap.active) == snap.active:
        return "paused"
    if any(not t["done"] for t in snap.projects.get(snap.active, {}).get("tasks", [])):
        return "task"
    return None


def _rotate(kinds, last):
    """Avoid letting a long-running project or promise crowd out other open work."""
    order = ("commitment", "goal", "task")
    if last in order:
        start = order.index(last) + 1
        order = order[start:] + order[:start]
    return next((kind for kind in order if kind in kinds), None)


def schedule_smart_check_in(config, sched, guard, notify, *, telemetry=None, now=datetime.now):
    """Poll consent first so voice changes work without a restart."""
    from ..memory import MemoryStore
    from ..research.agent import is_idle
    from .reminders import ReminderStore

    settings = BriefSettings.from_config(config)
    hours = _hours(config, settings)
    if not hours or notify is None:
        return False
    fixed = settings.check_in_at
    after = tuple(map(int, fixed.split(":"))) if fixed else None
    session = config.get("app", "default_session", default="default")
    path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
    raw = str(config.get("calendar", "ics_path", default="") or "").strip()
    calendar = str(config.resolve_path(raw)) if raw and "calendar" in settings.sections else ""

    def tick():
        stamp = now()
        if not hours[0] <= stamp.hour < hours[1] or not path.exists():
            return
        if after and (stamp.hour, stamp.minute) <= after:
            return  # Give the fixed-time prompt first use of the shared daily allowance.
        day, slot = stamp.date().isoformat(), stamp.hour // 2
        with closing(MemoryStore(path)) as memory:
            revision, state = memory.smart_check_in(session)
            smart, personal = state.get("enabled") is True, state.get("personal") is True
            if (not (smart or personal) or day in (state.get("day"), state.get("skip"))
                    or _snoozed(state, stamp) or slot in _quiet_slots(state, stamp)):
                return
            profile = preferences(config, memory.reply_preferences(session))
            if profile["suggestions"] == "requested" or not is_idle(telemetry, 5, stamp.timestamp()):
                return
            snap = memory.work_snapshot(session)
            if snap.state.get("phase") == "active":
                return
            source = ReminderStore(path) if "reminders" in settings.sections else None
            try:
                agenda = Agenda.read(stamp, settings.sections, calendar, source)
                if (calendar and agenda.calendar_error) or (source and agenda.reminder_error):
                    return
                timed = agenda.timed()
                distance = timed[0][0] - stamp if timed else timedelta.max
                if agenda.ongoing() or distance < timedelta(minutes=5):
                    return
                reason = _reason(agenda, snap, source, smart, personal, distance)
                personal_revision = None
                if personal and reason in (None, "task"):
                    personal_revision, kinds = memory.open_personal_kinds(session)
                    if reason == "task":
                        kinds.add("task")
                    reason = _rotate(kinds, state.get("reason"))
            finally:
                if source is not None:
                    source.close()
            if not reason or now().replace(second=0, microsecond=0) != stamp.replace(second=0, microsecond=0):
                return
            state.update(day=day, slot=slot, reason=reason, feedback=_feedback(state, stamp))
            state.pop("snooze_until", None)
            if not memory.save_smart_check_in(session, revision, state, work_version=snap.version,
                                              personal_revision=personal_revision):
                return
        prompt = _prompt(reason, profile["language"] == "hinglish")
        notify("Nandi check-in", prompt, spoken="" if state.get("text_only") else prompt)

    sched.every("smart-check-in", 300, guard(tick))
    return True
