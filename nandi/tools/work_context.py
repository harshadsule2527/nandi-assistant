"""Explicit, private focus sessions. Saved words are never dispatched as commands."""

from __future__ import annotations

import re
import sys
import time
from contextlib import closing

from ..logging_setup import get_logger
from ..redact import has_secret
from .base import Tool, ToolResult
from .priorities import Agenda, priority
from .reply_preferences import preferences
from .schedule import first_conflict

log = get_logger("nandi.work_context")
_CHANGED = "Your work or project changed. Please ask again."
_EMPTY = 'No focus session saved. Say "start a focus session on" followed by what you are doing.'
_READ = {"read", "back", "window"}
_COMMANDS = {
    "window": r"(?:show (?:me )?my work window|what(?:['\u2019]s| is) my work window|"
              r"what (?:work can i do|can i work on) (?:right )?now|abhi kya kaam karun)",
    "start": r"(?:start|begin) (?:a |my )?focus session(?: on (.+))?|focus session shuru karo",
    "pause": r"(?:(?:pause (?:my work|(?:my )?focus session)|i (?:got|was) interrupted|"
             r"kaam pause karo)(?:[,:] *(.+)| (?:at|with note|and remember) (.+))?)",
    "resume": r"resume (?:my work|(?:my )?focus session)|kaam resume karo",
    "end": r"(?:end|stop|finish) (?:my |the )?focus session|(?:clear|forget) my work context"
           r"|focus session band karo",
    "read": r"what (?:was|am) i working on|(?:show|read) my work context|focus session status"
            r"|get me back on track|main kya kar raha tha",
    "back": r"i(?:['\u2019]m| am) back|main wapas aa gaya",
}


def work_candidate(text):
    """Hide potential topics and return notes before voice or tracing prints a request."""
    text = " ".join(text.split())
    return bool(re.search(r"\b(?:focus session|(?:pause|resume) my work|(?:got|was) interrupted|"
                          r"work (?:window|context|check[ -]?ins?)|kaam (?:pause|resume)|"
                          r"what (?:was|am) i working on|abhi kya kaam karun)\b", text, re.I))


def work_line(snapshot, mixed=False):
    """Use the latest project wording, including corrections made while paused."""
    state = snapshot.state
    subject = snapshot.subject(state).rstrip(".")
    prefix = {
        "active": ("Current focus", "Abhi ka kaam"),
        "paused": ("Paused", "Ruka hua kaam"),
        "idle": ("Paused after PC inactivity", "PC idle hone par pause hua"),
        "switched": ("Paused when you switched projects", "Project badalne par pause hua"),
    }[state["phase"]][bool(mixed)]
    return f"{prefix}, {subject}."


class WorkContextTool(Tool):
    name = "work_context"
    description = "Save, pause, review or resume a private focus session."
    answers_directly = True

    def __init__(self, config, memory, brief):
        self.config = config
        self.memory = memory
        self.brief = brief

    def match(self, text):
        t = " ".join(text.split()).rstrip(".?!")
        t = re.sub(r"^(?:(?:hey |hi )?nandi[ ,]+)?(?:please )?", "", t, flags=re.I)
        for op, pattern in _COMMANDS.items():
            match = re.fullmatch(pattern, t, re.I)
            if match:
                value = next((g for g in match.groups() if g), "")
                return {"op": op, "value": value.strip(),
                        "mixed": t.lower().startswith(("kaam ", "main ", "abhi ")) or t.lower().endswith(" karo")}
        return None

    def confirm_action_for(self, args):
        return None if args["op"] in _READ else "work_change"

    def validate(self, args):
        op, value = args["op"], args["value"]
        if op in _READ:
            return None
        if len(value) > 400 or has_secret(value):
            return ToolResult(False, "Keep work notes to 400 characters or fewer and leave out passwords and keys.")
        snap = self.memory.work_snapshot(args["session"])
        if args.setdefault("version", snap.version) != snap.version:
            return ToolResult(False, _CHANGED)
        state = dict(snap.state)
        if op == "start" or (op == "pause" and not state):
            if state:
                return ToolResult(False, 'A focus session already exists. Resume it or say "end focus session" first.')
            if op == "start" and value:
                state["topic"] = value
            else:
                tasks = snap.projects.get(snap.active, {}).get("tasks", [])
                index = next((i for i, task in enumerate(tasks) if not task["done"]), None)
                if index is None:
                    return ToolResult(False, 'No open task on an active project. Say "start a focus session on" '
                                             "and name an activity.")
                state.update(project=snap.active, index=index)
            state["phase"] = "active"
        elif not state:
            return ToolResult(False, _EMPTY)
        if op == "pause":
            if state["phase"] != "active" and not value:
                return ToolResult(False, "Your work is already paused.")
            state["phase"] = "paused"
            state.pop("since", None)
            if value:
                state["note"] = value
        elif op == "resume":
            if state["phase"] == "active":
                return ToolResult(False, "Your focus session is already active.")
            if "project" in state and state["project"] != snap.active:
                name = snap.projects[state["project"]]["name"]
                return ToolResult(False, f'This work belongs to {name}. Say "switch to project {name}" first.')
            state["phase"] = "active"
        args.update(subject=snap.subject(state), state=state)
        return None

    def describe(self, args):
        subject, op = args["subject"], args["op"]
        if op == "end":
            return f'clear the focus session for "{subject}" and its note, leaving project tasks unchanged'
        if op == "pause" and args["value"]:
            return f'pause "{subject}" and set the return note to "{args["value"]}"'
        return f'{op} the focus session for "{subject}"'

    def _read(self, session, args):
        snap = self.memory.work_snapshot(session)
        profile = preferences(self.config, self.memory.reply_preferences(session))
        mixed = profile["language"] == "hinglish" or (profile["language"] == "auto" and args["mixed"])
        suggestions = profile["suggestions"] != "requested"
        if args["op"] == "window":
            from .work_window import review_window
            message = review_window(self.brief, snap, mixed)
            if self.memory.work_snapshot(session).version != snap.version:
                return ToolResult(False, _CHANGED)
            return ToolResult(True, message)
        if args["op"] == "back":
            # A greeting alone does not authorize reading private work aloud.
            text = "Welcome back."
            if suggestions and snap.state:
                text += (' Poochho, "Main kya kar raha tha?"' if mixed else
                         ' You have a saved focus session. Ask "What was I working on?"')
            return ToolResult(True, text)
        if not snap.state:
            return ToolResult(True, _EMPTY if suggestions else "No focus session saved.")
        state = snap.state
        parts = [work_line(snap, mixed)]
        if state.get("note"):
            label = "Aapka note" if mixed else "Your return note"
            parts.append(f"{label}, {state['note'].rstrip('.')}.")
        if suggestions:
            brief = self.brief
            agenda = Agenda.read(brief.now(), brief.settings.sections, brief.ics_path, brief.reminders)
            warning = priority(agenda, None, mixed, brief=True)
            if warning:
                parts.insert(0, warning)
                if conflict := first_conflict(agenda.events, after=agenda.now):
                    parts.append(conflict)
            elif "project" in state and state["project"] != snap.active:
                name = snap.projects[state["project"]]["name"]
                parts.append(f'To return, say "switch to project {name}".')
            elif state["phase"] != "active":
                parts.append('Bolo "kaam resume karo".' if mixed else 'Say "resume my work" to continue.')
        return ToolResult(True, " ".join(parts))

    def run(self, args):
        session, op = args["session"], args["op"]
        if op in _READ:
            return self._read(session, args)
        state = {} if op == "end" else dict(args["state"])
        if op in {"start", "resume"} and _idle_minutes(self.config):
            state["since"] = time.time()
        if not self.memory.save_work(session, args["version"], state):
            return ToolResult(False, _CHANGED)
        if op == "end":
            return ToolResult(True, "Focus session cleared. Project tasks are unchanged.")
        if op == "pause":
            return ToolResult(True, 'Paused. Ask "What was I working on?" when you return.')
        return ToolResult(True, f'Focusing on {args["subject"].rstrip(".")}.')


def _idle_minutes(config):
    minutes = config.get("focus", "idle_pause_minutes", default=0)
    if type(minutes) is not int or not 0 <= minutes <= 1440:
        log.warning("Ignoring invalid focus idle pause setting")
        return 0
    return minutes


def schedule_idle_pause(config, sched, guard, *, idle=None, clock=time.time):
    """Optional Windows idle duration only. Never capture keys, app names, audio or screen contents."""
    minutes = _idle_minutes(config)
    if not minutes:
        return False
    if idle is None:
        if sys.platform != "win32":
            return False
        from ..usage.tracker import idle_seconds
        idle = idle_seconds
    session = config.get("app", "default_session", default="default")
    path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))

    def check():
        from ..memory import MemoryStore
        with closing(MemoryStore(path)) as memory:
            snap = memory.work_snapshot(session)
            state = snap.state
            if state.get("phase") != "active" or "since" not in state or clock() - state["since"] < minutes * 60:
                return
            if idle() >= minutes * 60:
                state["phase"] = "idle"
                state.pop("since")
                memory.save_work(session, snap.version, state)

    sched.every("focus-idle-pause", 60, guard(check))
    return True
