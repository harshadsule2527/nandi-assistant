"""Approved, restartable plan jobs. The only effects are a focus change and a private receipt."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
from datetime import datetime

from ..logging_setup import get_logger
from ..memory import MemoryStore
from ..scheduler.jobs import scheduler_available
from .base import ToolResult
from .calendar_read import events_between
from .morning_brief import BriefSettings
from .work_context import _idle_minutes

log = get_logger("nandi.plan_jobs")
_CHANGED = "The plan, focus or job changed. Please check the plan again."
_BUSY = {"queued", "retrying", "active"}
_RETRIES = (30, 90)
_JOB = r"(?:my |the )?(?:background )?plan (?:job|timer|check|run)"
_MINUTES = r"(\d{1,4}) (?:minutes?|mins?)"
_BLOCK = re.compile(
    rf"(?:(?:start|schedule|run) (?:the |my )?next (?:plan )?step|focus on (?:my |the )?plan)"
    rf"(?: in {_MINUTES})? for {_MINUTES}", re.I)
_CHECK = re.compile(rf"(?:run (?:my )?plan checks?|check (?:my |the )?plan)"
                    rf"(?: in (?:the )?background)?(?: for (?:the next )?{_MINUTES})?", re.I)


def match_job(text):
    if re.fullmatch(rf"(?:(?:show|verify|check) {_JOB}(?: status)?|{_JOB} status|plan (?:job|run) dikhao)", text, re.I):
        return {"op": "job", "action": "status"}
    if re.fullmatch(rf"(?:cancel|stop) {_JOB}|plan (?:job|run) band karo", text, re.I):
        return {"op": "job", "action": "cancel"}
    if re.fullmatch(rf"retry {_JOB}", text, re.I):
        return {"op": "job", "action": "retry"}
    if m := _BLOCK.fullmatch(text):
        return {"op": "job", "action": "focus", "delay": int(m[1] or 0), "minutes": int(m[2])}
    if m := _CHECK.fullmatch(text):
        return {"op": "job", "action": "check", "delay": 0, "minutes": int(m[1] or 25)}
    if re.match(r"(?:start|schedule|run) (?:the |my )?next (?:plan )?step (?:in|for)\b"
                r"|focus on (?:my |the )?plan (?:in|for)\b|run (?:my )?plan checks?\b", text, re.I):
        return {"op": "job", "action": "invalid"}
    return None


def _sources(config):
    sections = BriefSettings.from_config(config).sections
    raw = str(config.get("calendar", "ics_path", default="") or "").strip()
    calendar = str(config.resolve_path(raw)) if raw and "calendar" in sections else ""
    return calendar, "reminders" in sections


def _scope(config):
    path, reminders = _sources(config)
    return {"calendar": hashlib.sha256(path.encode()).hexdigest() if path else "", "reminders": reminders}


def _coverage(scope):
    return " ".join(["Calendar included." if scope["calendar"] else "No calendar connected.",
                     "Reminders included." if scope["reminders"] else "Reminders excluded."])


def _when(ts):
    return datetime.fromtimestamp(ts).strftime("%d %b at %H:%M:%S")


def _current(job, snap):
    if job["work"] != snap.revision:
        return False
    # Once started, preserve the deadline through unrelated project edits, but
    # never pause a replacement focus or one the user manually resumed.
    if job["status"] == "active":
        return (snap.state.get("phase") == "active" and snap.state.get("project") == snap.active
                and snap.state.get("index") == job["index"])
    return job["project"] == snap.project_revision


def _paused(snap):
    state = dict(snap.state, phase="paused")
    state.pop("since", None)
    return state


def busy(job, snap):
    waiting = job.get("blocks") and job.get("status") == "paused"
    return bool((job.get("status") in _BUSY or waiting) and _current(job, snap))


def _status(job, snap):
    if not job:
        return "No plan job in this session."
    state = job["status"]
    if state == "cancelled":
        return "Job cancelled."
    if state == "completed":
        return "Plan run complete. You confirmed the last step."
    blocks = job.get("blocks")
    if state == "stale" or ((state in _BUSY or blocks and state == "paused") and not _current(job, snap)):
        return "Stopped because the plan, focus or source settings changed."
    retry = '' if blocks else ' Say "retry plan job".'
    reason = {
        "queued": "Queued.",
        "retrying": f'Verification failed. Next attempt on {_when(job.get("due", job["end"]))}.',
        "active": (f'Could not pause. Next attempt on {_when(job.get("due", job["end"]))}.'
                   if job.get("pause_attempts") else "Verified focus is active."),
        "paused": "Verified that the timed session paused. No task was marked complete.",
        "checked": "Window checked. No conflict found in the included sources.",
        "blocked": "A calendar event or reminder overlaps this window. I didn't start focus.",
        "expired": "The approved window has passed. I didn't start focus.",
        "failed": "Schedule checks failed three times. Check the local sources." + retry,
        "unverified": "Focus verification failed three times. No start was saved." + retry,
        "pause_failed": 'I could not verify the pause. Check your focus and say "pause my work" if needed.',
    }[state]
    details = (f'Plan step {job["index"] + 1}. {reason} Window from {_when(job["start"])} '
               f'to {_when(job["end"])}. {_coverage(job["scope"])}')
    if blocks:
        if state not in _BUSY and state != "paused":
            return details + ' The run stopped. Say "reschedule my plan" to review new times.'
        if job["project"] != snap.project_revision:
            return details + " Plan changed. Later blocks will not start."
        if state == "paused":
            details += ' Waiting for you to say "finish plan step" and confirm.'
            details += ' For more time, say "reschedule my plan".'
        for index, start, end in blocks[1:]:
            details += f" After confirmation, step {index + 1} from {_when(start)} to {_when(end)}."
    return details


def validate_job(memory, config, args, snap):
    action = args["action"]
    if action == "invalid":
        return ToolResult(False, 'Try "start next plan step in 10 minutes for 25 minutes".')
    rev, job = memory.plan_job(args["session"])
    if args.setdefault("job_revision", rev) != rev:
        return ToolResult(False, _CHANGED)
    pending = busy(job, snap)
    if action == "status":
        return None
    if action == "cancel":
        if not pending:
            return ToolResult(False, "No pending or running plan job.")
        args["pause"] = job["status"] == "active"
        args["sequence"] = bool(job.get("blocks"))
        return None
    if not scheduler_available():
        return ToolResult(False, "The background scheduler isn't installed. Use the manual plan steps.")
    if pending:
        return ToolResult(False, 'A plan job is already pending or running. Say "show plan job" or "cancel plan job".')
    if action == "retry":
        if job.get("blocks"):
            return ToolResult(False, 'Say "run my plan" to review new times for all unfinished steps.')
        if job.get("status") not in {"blocked", "expired", "failed", "unverified"} or not _current(job, snap):
            return ToolResult(False, "No failed, blocked or expired job for this step. Request a new job.")
        action = job["kind"]
        args.update(action=action, delay=0, minutes=round((job["end"] - job["start"]) / 60))
    if not 1 <= args["minutes"] <= 180 or args["delay"] > 1440:
        return ToolResult(False, "Choose 1 to 180 minutes, starting within the next 24 hours.")
    project = snap.projects.get(snap.active, {})
    if not project.get("plan"):
        return ToolResult(False, "Choose an active plan first.")
    index = next((i for i, t in enumerate(project["tasks"]) if not t["done"]), None)
    if index is None:
        return ToolResult(False, "All steps complete.")
    if action == "focus" and snap.state:
        if (snap.state.get("project") != snap.active or snap.state.get("index") != index
                or snap.state["phase"] == "active"):
            return ToolResult(False, "Pause this step or end the other focus session first.")
    scope = _scope(config)
    if args.setdefault("scope", scope) != scope:
        return ToolResult(False, _CHANGED)
    if not any(scope.values()):
        return ToolResult(False, "No schedule sources are enabled. Use the manual plan steps.")
    args.update(index=index, task=project["tasks"][index]["text"], name=project["name"])
    return None


def describe_job(args):
    if args["action"] == "cancel":
        if args["sequence"]:
            return "cancel the entire plan run" + (" and pause its focus session" if args["pause"] else "")
        return "cancel this timer and pause its focus session" if args["pause"] else "cancel the pending plan job"
    subject = f'step {args["index"] + 1} of "{args["name"]}", "{args["task"]}"'
    when = f'in {args["delay"]} minutes' if args["delay"] else "after confirmation"
    effect = ("start or resume focus if clear, then pause it at the end" if args["action"] == "focus"
              else "report the result without starting focus")
    return (f'check a {args["minutes"]}-minute window {when} for {subject} and {effect}? '
            f'{_coverage(args["scope"])} Allow background checks, up to two retries per action and silent alerts')


def run_job(memory, args, snap, now):
    session = args["session"]
    revision, job = memory.plan_job(session)
    if revision != args["job_revision"]:
        return ToolResult(False, _CHANGED)
    if args["action"] == "status":
        return ToolResult(True, _status(job, snap))
    focus = None
    if args["action"] == "cancel":
        if args["pause"]:
            focus = _paused(snap)
        job = {"status": "cancelled"}
        reply = "Job cancelled." + (" Focus paused." if focus else "")
    else:
        start = now.timestamp() + args["delay"] * 60
        job = dict(status="queued", kind=args["action"], due=start, start=start,
                   end=start + 60 * args["minutes"], attempts=0, index=args["index"],
                   project=snap.project_revision, work=snap.revision, scope=args["scope"])
        reply = f'Queued for {_when(start)}. Say "show plan job" to check progress.'
    if not memory.save_plan_job(session, revision, job, snap.version, focus=focus):
        return ToolResult(False, _CHANGED)
    return ToolResult(True, reply)


def _conflict(config, memory, start, end):
    calendar, reminders = _sources(config)
    if calendar:
        lower, upper = datetime.fromtimestamp(start), datetime.fromtimestamp(end)
        events = events_between(calendar, lower.date(), upper.date(), strict=True)
        if any(e["start"] < upper and (e["end"] > lower or e["start"] >= lower) for e in events):
            return True
    return reminders and memory.reminder_in_window(start, end)


def _retry(job, now, failure):
    if job["attempts"] > len(_RETRIES):
        job.pop("due", None)
        return failure
    job["due"] = min(now + _RETRIES[job["attempts"] - 1], job["end"])
    return "retrying"


def _advance(memory, config, session, clock):
    """Retry reads or rolled-back writes only. Concurrent workers race on one atomic receipt."""
    rev, job = memory.plan_job(session)
    now = clock().timestamp()
    if job.get("status") not in _BUSY or job.get("due") is None or job["due"] > now:
        return None
    snap = memory.work_snapshot(session)
    focus = None
    if not _current(job, snap):
        status = "stale"
    elif job["status"] == "active":
        status, focus = "paused", _paused(snap)
        job["work"] = snap.revision + 1
    elif now >= job["end"]:
        status = "expired"
    elif job["scope"] != _scope(config):
        status = "stale"
    else:
        job["attempts"] += 1
        try:
            conflict = _conflict(config, memory, job["start"], job["end"])
        except (OSError, sqlite3.Error, ValueError, OverflowError):
            status = _retry(job, now, "failed")
        else:
            now = clock().timestamp()
            if now >= job["end"]:
                status = "expired"
            elif conflict:
                status = "blocked"
            elif job["kind"] == "check":
                status = "checked"
            elif job["kind"] == "focus":
                status = "active"
                focus = dict(snap.state, project=snap.active, index=job["index"], phase="active")
                if _idle_minutes(config):
                    focus["since"] = now
                job.update(due=job["end"], work=snap.revision + 1)
            else:
                return None
    job["status"] = status
    if status not in _BUSY:
        job.pop("due", None)
    try:
        recheck = job["scope"]["reminders"] and status in {"active", "checked"}
        if memory.save_plan_job(session, rev, job, snap.version, focus=focus, check_reminders=recheck):
            return status
    except sqlite3.IntegrityError:
        # The transaction rolled back. Record a bounded retry without the rejected change.
        if focus is None:
            raise
        job["work"] = snap.revision
        if status == "paused":
            n = job.get("pause_attempts", 0)
            if n < len(_RETRIES):
                job.update(status="active", pause_attempts=n + 1, due=now + _RETRIES[n])
            else:
                job["status"] = "pause_failed"
        else:
            job["status"] = _retry(job, now, "unverified")
        if memory.save_plan_job(session, rev, job, snap.version):
            return "retrying" if job["status"] == "active" else job["status"]
    return None


def schedule_plan_jobs(config, sched, guard, notify, *, clock=datetime.now):
    path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))

    def tick():
        sessions = MemoryStore.due_plan_jobs(path, clock().timestamp())
        if not sessions:
            return
        with closing(MemoryStore(path)) as memory:
            for session in sessions:
                try:
                    status = _advance(memory, config, session, clock)
                    if notify and status and status != "retrying":
                        notify("Nandi", 'Plan update. Say "show plan job" for details.', spoken="")
                except Exception as exc:  # A bad job must not starve other sessions or expose its text.
                    log.warning("Plan job unavailable (%s)", type(exc).__name__)

    sched.every("plan-jobs", 10, guard(tick), first_in=2)
