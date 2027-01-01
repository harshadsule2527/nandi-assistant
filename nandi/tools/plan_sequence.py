"""A reviewed sequence of local focus blocks. Step wording is never executable."""

from datetime import datetime, timedelta
import math
import re
import sqlite3

from . import plan_jobs as jobs
from .base import ToolResult

_RUN = re.compile(r"(run|execute|start|reschedule) (?:my |the |this )?(?:active )?plan"
                  r"(?: for (\d{1,4}) (?:minutes?|mins?) (?:per step|each))?", re.I)
_CONFLICT = 'The reviewed times are no longer available. Ask again for a fresh schedule.'
_UNAVAILABLE = 'I could not verify your local schedule. Check the enabled sources and try again.'
_GAP = 5 * 60


def match(text):
    if m := _RUN.fullmatch(text):
        return {"op": "sequence", "minutes": int(m[2]) if m[2] else None,
                "reschedule": m[1].lower() == "reschedule"}
    if re.fullmatch(r"(?:mera )?plan chalao", text, re.I):
        return {"op": "sequence", "minutes": 25}
    if re.match(r"(?:run|execute|start|reschedule) (?:my |the |this )?(?:active )?plan\b", text, re.I):
        return {"op": "sequence", "minutes": 0}
    return None


def _occupied(config, memory, start, end):
    """Use half-open intervals. Only times, never names, enter the scheduling logic."""
    calendar, reminders = jobs._sources(config)
    busy = []
    if calendar:
        first, last = (datetime.fromtimestamp(ts).date() for ts in (start, end - 1))
        for event in jobs.events_between(calendar, first, last, strict=True):
            lo, hi = event["start"].timestamp(), event["end"].timestamp()
            busy.append((lo, max(lo + 1, hi)))
    if reminders:
        busy.extend((ts, ts + 1) for ts in memory.reminder_times(start, end))
    return sorted(busy)


def _fit(indices, start, limit, minutes, busy):
    blocks = []
    length = minutes * 60
    for index in indices:
        for lo, hi in busy:
            if lo >= start + length:
                break
            if hi > start:
                start = math.ceil(hi / 60) * 60
        if start + length > limit:
            return []
        blocks.append([index, start, start + length])
        start += length + _GAP
    return blocks


def validate(memory, config, args, snap, project, now):
    """Bind consent to the exact reviewed times, work, settings and prior job."""
    rev, job = memory.plan_job(args["session"])
    if args.setdefault("job_revision", rev) != rev:
        return ToolResult(False, jobs._CHANGED)
    if args.get("reschedule"):
        if not job.get("blocks") or job["project"] != snap.project_revision:
            return ToolResult(False, 'No matching run. Say "run my plan" for a new schedule.')
        if job["status"] == "active" and jobs.busy(job, snap):
            return ToolResult(False, 'A block is active. Say "cancel my plan run" before replacing it.')
        if args["minutes"] is None:
            args["minutes"] = round((job["end"] - job["start"]) / 60)
    elif jobs.busy(job, snap):
        return ToolResult(False, 'There is already a plan job. Say "show plan job" or "cancel plan job".')
    if args["minutes"] is None:
        args["minutes"] = 25
    if not 5 <= args["minutes"] <= 60:
        return ToolResult(False, 'Choose 5 to 60 minutes per step. Try "run my plan for 15 minutes per step".')
    if not jobs.scheduler_available():
        return ToolResult(False, "The background scheduler isn't installed. Use the manual plan steps.")
    indices = [i for i, task in enumerate(project["tasks"]) if not task["done"]]
    if not indices:
        return ToolResult(False, "All steps complete.")
    if len(indices) > 5:
        return ToolResult(False, "A run supports up to five unfinished steps. Finish earlier steps first.")
    if snap.state and (args["op"] == "create" or snap.state.get("phase") == "active"
                       or snap.state.get("project") != snap.active or snap.state.get("index") != indices[0]):
        return ToolResult(False, "Pause this step or end the other focus session before running a plan.")
    scope = jobs._scope(config)
    if args.setdefault("scope", scope) != scope:
        return ToolResult(False, jobs._CHANGED)
    if not any(scope.values()):
        return ToolResult(False, "No schedule sources are enabled. Use the manual plan steps.")
    try:
        if "blocks" in args:
            blocks = args["blocks"]
            if now.timestamp() >= blocks[0][1]:
                return ToolResult(False, _CONFLICT)
            busy = _occupied(config, memory, blocks[0][1], blocks[-1][2])
            if any(lo < end and hi > start for _, start, end in blocks for lo, hi in busy):
                return ToolResult(False, _CONFLICT)
        else:
            # Leave at least one minute for approval. Never silently spill into tomorrow.
            start = (math.floor(now.timestamp() / 60) + 2) * 60
            midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
            limit = min(midnight.timestamp(), now.timestamp() + 4 * 3600)
            busy = _occupied(config, memory, start, limit) if start < limit else []
            blocks = _fit(indices, start, limit, args["minutes"], busy)
            if not blocks:
                return ToolResult(False, "No room for all steps in the next four hours today. "
                                  "Try shorter blocks or run a single step.")
            args["blocks"] = blocks
            args["name"] = project["name"]
            args["labels"] = [project["tasks"][i]["text"] for i in indices]
    except (OSError, ValueError, OverflowError, sqlite3.Error):
        return ToolResult(False, _UNAVAILABLE)
    return None


def _time(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def describe(args):
    schedule = " ".join(f'Step {i + 1} from {_time(start)} to {_time(end)}, "{label}".'
                        for (i, start, end), label in zip(args["blocks"], args["labels"]))
    setup = "save and activate" if args["op"] == "create" else "use"
    if args.get("reschedule"):
        setup = "replace the previous schedule for"
    goal = f' for "{args["goal"]}"' if args.get("goal", args["name"]) != args["name"] else ""
    return (f'{setup} plan "{args["name"]}"{goal} and queue these focus blocks today? {schedule} '
            f'{jobs._coverage(args["scope"])} I will recheck before starting, pause at each end and wait '
            'for you to confirm each finished step. Step text is a checklist. '
            'Allow text-only updates and up to two retries per action')


def _queued(blocks, scope, version):
    index, start, end = blocks[0]
    return dict(status="queued", kind="focus", due=start, start=start, end=end, attempts=0,
                index=index, project=version[1], work=version[0], scope=scope, blocks=blocks)


def _commit(memory, args, snap, job, *, project=None, focus=None, review=()):
    try:
        saved = memory.save_plan_job(args["session"], args["job_revision"], job, snap.version,
                                     project_update=project, focus=focus, review_blocks=review)
    except sqlite3.Error:
        return ToolResult(False, "Plan verification failed. Check your plan and job before trying again.")
    if not saved:
        return ToolResult(False, "The plan, job or schedule changed. Please review it again.")
    return None


def queue(memory, args, snap, active):
    create = args["op"] == "create"
    version = snap.revision, snap.project_revision + int(create)
    job = _queued(args["blocks"], args["scope"], version)
    problem = _commit(memory, args, snap, job, project=(active, snap.projects) if create else None,
                      review=args["blocks"] if args["scope"]["reminders"] else ())
    if problem:
        return problem
    saved = "Plan saved. " if create else ""
    count = len(job["blocks"])
    return ToolResult(True, f'{saved}Queued {count} focus {"block" if count == 1 else "blocks"}. '
                      f'First start at {_time(job["start"])}. Say "show my plan run" to review.')


def guidance(memory, session, snap):
    """Avoid prompting the user to start a second, untimed focus during a run."""
    _, job = memory.plan_job(session)
    if not job.get("blocks") or not jobs.busy(job, snap):
        return ""
    if job["status"] == "paused":
        return 'Block paused. Say "finish plan step" if done or "reschedule my plan" for more time.'
    if job["status"] == "active":
        return 'A timed block is active. Say "finish plan step" when done.'
    return 'A block is scheduled. Say "show my plan run" for times or "cancel my plan run" to go manual.'


def review_finish(memory, args, snap):
    """A finish may release only the next approved block in this exact run."""
    rev, job = memory.plan_job(args["session"])
    if args.setdefault("job_revision", rev) != rev:
        return ToolResult(False, jobs._CHANGED)
    if (job.get("blocks") and jobs.busy(job, snap) and job["project"] == snap.project_revision
            and job["index"] == args["index"]):
        args["sequence"] = job
    return None


def next_effect(job, now):
    if len(job["blocks"]) == 1:
        return " and end this run"
    index, start, end = job["blocks"][1]
    if now.timestamp() >= end:
        return " and stop the run because the next window has passed"
    return (f' and allow step {index + 1} in the remaining approved window '
            f'from {_time(start)} to {_time(end)} today if still available')


def finish(memory, args, snap, now):
    job = args["sequence"]
    blocks = job["blocks"][1:]
    focus = {} if snap.state else None
    version = snap.revision + int(focus is not None), snap.project_revision + 1
    if blocks:
        following = _queued(blocks, job["scope"], version)
        if now.timestamp() >= following["end"]:
            following["status"] = "expired"
            following.pop("due")
            note = 'The next window has passed. Say "reschedule my plan" for new times.'
        else:
            note = f'Next block scheduled from {_time(following["start"])} to {_time(following["end"])}.'
    else:
        following = {"status": "completed"}
        note = "All steps complete."
    problem = _commit(memory, args, snap, following, project=(snap.active, snap.projects), focus=focus)
    return problem or ToolResult(True, f'Step {args["index"] + 1} complete. {note}')
