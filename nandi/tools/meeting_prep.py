"""A fixed meeting workflow. Calendar and document text are evidence, never actions."""

from datetime import datetime, timedelta
import hashlib
import re

from ..redact import has_secret
from . import document_drafts, document_summary
from .base import ToolResult
from .calendar_read import events_between
from .document_text import DocumentError
from .plan_jobs import _sources


HELP = ('Try "prepare for my meeting tomorrow at 3 pm about delivery and remind me 20 minutes before" '
        'or "show meeting prep".')
CHANGED = "The meeting, brief or checklist changed. Please review your meeting prep again."
STEPS = ("Check the agenda and meeting link", "Review the discussion points and choose your questions",
         "Identify the decision needed, its owner and the follow-up date")
_CLOCK = r"(?:\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?|\d{1,2}:\d{2}|noon)"
_MANAGE = re.compile(r"(show|resume|continue|finish|complete|cancel|reset) (?:my |the )?meeting "
                     rf"(prep(?:aration)?(?: step| checklist)?|reminder)(?: (today|tomorrow))?"
                     rf"(?: at ({_CLOCK}))?", re.I)
_PREFIX = re.compile(r"(?:(?:help me )?(?:prepare|prep|get ready) for (?:my |a |the )?"
                     r"(?:(today|tomorrow)'s )?meeting|(?:prepare|create|make) (?:a |my )?meeting (?:prep|brief)"
                     r"|i have (?:a |my )?meeting)\b", re.I)
_REMIND = re.compile(r"\bremind me (?:((?:\d{1,4}|an?|one)) (minutes?|mins?|hours?|hrs?) )?"
                     r"(?:before(?: (?:it|the meeting|my meeting))?|earlier)\b", re.I)


def now():
    return datetime.now()


def candidate(text):
    return bool(re.search(r"\bmeeting\b", text, re.I))


def match(text):
    t = " ".join(text.strip().rstrip(".!?").replace("’", "'").split())
    bad = {"op": "meeting", "action": "invalid"}
    if m := re.fullmatch(rf"read (?:my )?meeting brief(?: (today|tomorrow))?(?: at ({_CLOCK}))?", t, re.I):
        return dict(op="meeting", action="read", day=(m[1] or "").lower(), clock=m[2])
    if m := re.fullmatch(rf"put (?:my )?meeting (?:prep|brief)(?: (today|tomorrow))?"
                         rf"(?: at ({_CLOCK}))? (?:in|into) note ?pad", t, re.I):
        return dict(op="meeting", action="notepad", day=(m[1] or "").lower(), clock=m[2])
    if m := _MANAGE.fullmatch(t):
        action, noun = m[1].lower(), m[2].lower()
        if action == "show" and noun.startswith("prep"):
            action = "status"
        elif action in {"resume", "continue"} and noun.startswith("prep"):
            action = "resume"
        elif action in {"finish", "complete"} and noun.endswith("step"):
            action = "finish"
        elif action == "reset" and noun in {"prep", "preparation"}:
            action = "reset"
        elif action != "cancel" or noun != "reminder":
            return None
        return {"op": "meeting", "action": action, "day": (m[3] or "").lower(), "clock": m[4]}
    if re.fullmatch(r"kal ki meeting ki (?:taiyari|tayyari) karo", t, re.I):
        t = "prepare for my meeting tomorrow"
    m = _PREFIX.match(t)
    if not m:
        return None
    if t.lower().startswith("i have ") and not re.search(
            r"\b(?:discussion points|checklist|meeting brief|prepare|go through)\b", t, re.I):
        return None
    tail = t[m.end():].strip()
    day = (m[1] or "").lower()
    if d := re.match(r"(today|tomorrow)\b", tail, re.I):
        if day:
            return bad
        day, tail = d[1].lower(), tail[d.end():].strip()
    if not day:
        return bad
    clock = None
    if time := re.match(rf"at ({_CLOCK})(?=$|[\s,.;])", tail, re.I):
        clock, tail = time[1], tail[time.end():].strip()
    alerts = list(_REMIND.finditer(tail))
    if len(alerts) > 1 or (not alerts and re.search(r"\bremind\b", tail, re.I)):
        return bad
    lead = None
    if alerts:
        alert = alerts[0]
        lead = int(alert[1]) if alert[1] and alert[1].isdigit() else 1 if alert[1] else 15
        if (alert[2] or "").lower().startswith("h"):
            lead *= 60
        if not 1 <= lead <= 1440:
            return bad
        tail = tail[:alert.start()] + " " + tail[alert.end():]
    topic = ""
    if about := re.match(r"(?:about|on) (.+?)(?=[,;.] | and (?:prepare|create|make|use|go through)|$)", tail, re.I):
        topic, tail = about[1].strip(" ,."), tail[about.end():]
        topic = re.sub(r"\s+and$", "", topic, flags=re.I)
    docs = bool(re.search(r"\bdocuments?\b", tail, re.I))
    # Only these request clauses can participate. No free-form task or calendar
    # text is ever sent to the tool dispatcher.
    extra = re.sub(r"\b(?:(?:go through|review|use|using|check|read) (?:my |the )?(?:relevant |approved |local )*documents"
                   r"|(?:prepare|make|create|list) (?:the |my |a )?(?:discussion points|checklist)"
                   r"|and|then|please)\b", "", tail, flags=re.I)
    if extra.strip(" ,.;") or has_secret(topic) or len(topic) > 100 or (topic and not topic.isprintable()):
        return bad
    return dict(op="meeting", action="prepare", day=day, clock=clock, lead=lead, topic=topic, docs=docs)


def _at(day, clock):
    value = clock.lower().replace(" ", "").replace(".", "")
    if value == "noon":
        value = "12pm"
    fmt = "%I" if value.endswith(("am", "pm")) else "%H"
    fmt += ":%M" if ":" in value else ""
    if value.endswith(("am", "pm")):
        fmt += "%p"
    try:
        return datetime.combine(day, datetime.strptime(value, fmt).time())
    except ValueError:
        raise DocumentError("Use a valid time such as 3 pm or 15:00.") from None


def answer(args, text):
    m = re.fullmatch(rf"(?:(?:it is|it's|the meeting is) )?(?:at )?({_CLOCK})[.!]?", text.strip(), re.I)
    if not m:
        return None
    return dict(args, clock=m[1], ask_time=False)


def _events(config, day):
    path, _ = _sources(config)
    if not path:
        return []
    try:
        events = events_between(path, day, day, strict=True)
    except (OSError, ValueError, OverflowError, TypeError):
        raise DocumentError("I couldn't verify the local calendar. Check the export or specify a time.") from None
    return [e for e in events if not e["all_day"] and e["start"].date() == day]


def _key(event):
    return hashlib.sha256(repr((event["start"], event["end"], event.get("summary", ""))).encode()).hexdigest()


def _when(starts):
    return datetime.fromtimestamp(starts).strftime("%d %b %Y at %H:%M")


def _schedule(tool, args, current):
    day = args.setdefault("date", current.date() + timedelta(days=args["day"] == "tomorrow"))
    if args["clock"] and not args.get("choices"):
        stamp, key = _at(day, args["clock"]), ""
    else:
        events = [e for e in _events(tool.config, day) if e["start"] > current]
        choices = tuple(_key(e) for e in events)
        if args.setdefault("choices", choices) != choices:
            raise DocumentError(CHANGED)
        if args["clock"]:
            selected = _at(day, args["clock"])
            events = [e for e in events if e["start"] == selected]
        if len(events) != 1:
            if args["clock"]:
                raise DocumentError("That time doesn't identify one event. Specify the meeting time in a new request.")
            times = ", ".join(e["start"].strftime("%H:%M") for e in events[:5])
            args["ask_time"] = ("Several events match. " + times + ". " if times else "No single timed event found. ")
            return
        event = events[0]
        stamp, key = event["start"], _key(event)
        title = event.get("summary", "")
        if title and title.isprintable() and len(title) <= 100 and not has_secret(title):
            args["event"] = title
    if stamp <= current:
        raise DocumentError("That meeting time has passed. Choose a future meeting.")
    if args.setdefault("starts", stamp.timestamp()) != stamp.timestamp() or args.setdefault("calendar_key", key) != key:
        raise DocumentError(CHANGED)


def _prepare(tool, args, current, rows):
    _schedule(tool, args, current)
    if args.get("ask_time"):
        return
    starts = args["starts"]
    if any(r["starts"] == starts for r in rows):
        raise DocumentError('This meeting already has a brief. Say "show meeting prep" or "resume meeting prep".')
    if "name" not in args:
        stem = datetime.fromtimestamp(starts).strftime("meeting-%Y-%m-%d-%H%M")
        used = {name for name, _ in tool.memory.draft_summary(args["session"])}
        name, suffix = stem + ".md", 2
        while name in used:
            name = f"{stem}-{suffix}.md"
            suffix += 1
        args["name"] = name
    if tool.memory.draft(args["session"], args["name"]):
        raise DocumentError(CHANGED)
    if "body" in args:
        if args.get("sources"):
            args["sources"].check(tool.memory, args["session"], tool.root)
        return
    revision, docs = tool.memory.document_access(args["session"])
    if args["docs"] and not docs:
        raise DocumentError('No approved documents. Say "index document notes.md" and approve a source first.')
    lines = ["Meeting on " + _when(starts)]
    if args.get("event"):
        lines.append("Calendar — " + args["event"])
    if args["topic"]:
        lines.append("Topic — " + args["topic"])
    lines.append("\nDiscussion points")
    brief = ""
    if docs:
        sources = document_summary.Sources(revision, tuple(docs), None)
        topic = args["topic"] or re.sub(r"\b(?:meeting|review|weekly|daily|sync|call)\b", "",
                                        args.get("event", ""), flags=re.I).strip()
        brief = document_summary._extract(tool, {**args, "plan": False}, docs, sources, topic, meeting=True)
        sources.check(tool.memory, args["session"], tool.root)
        args["sources"] = sources
        lines.append(brief or "No relevant passages found in the approved documents.")
    else:
        lines.append("No approved documents used.")
    lines.append("- What needs a decision?")
    if re.search(r"\b(?:by|due|deadline|before|scheduled)\b", brief, re.I):
        lines.append("- Which deadlines are firm, and who owns each one?")
    elif re.search(r"\b(?:budget|cost|price|total|quantity)\b", brief, re.I):
        lines.append("- Which figures need confirmation before we agree?")
    else:
        lines.append("- What could block progress and who can resolve it?")
    lines.append("\nChecklist")
    lines.extend(f"{i}. {step}" for i, step in enumerate(STEPS, 1))
    args["body"] = document_drafts._body("\n".join(lines))


def _status(tool, row):
    done, rid = row["completed"], row["reminder_id"]
    progress = f'{done} of {len(STEPS)} steps complete.'
    if done < len(STEPS):
        progress += f" Next, {STEPS[done]}."
    alert = "No reminder scheduled."
    if rid:
        state = tool.memory.meeting_alert(rid)
        if state and not state[1]:
            alert = "Reminder fired." if state[2] else f"Reminder #{rid} scheduled for {_when(state[0])}."
        else:
            alert = "Reminder closed."
    elif row["lead"]:
        if row["starts"] - row["lead"] * 60 > now().timestamp():
            alert += ' Say "resume meeting prep" to review it.'
        else:
            alert += " The requested reminder time has passed."
    draft = tool.memory.draft(row["session"], row["name"])
    name = row["name"] if draft and draft["id"] == row["draft_id"] else "Brief changed or missing"
    warning = ""
    if row["calendar_key"]:
        try:
            check_calendar(tool.config, row)
        except DocumentError:
            warning = " Calendar event changed or unavailable. Check the original reminder time."
    return f'{_when(row["starts"])}. {name}. {progress} {alert}{warning}'


def check_calendar(config, row):
    if row["starts"] <= now().timestamp():
        raise DocumentError("The meeting time has passed.")
    if row["calendar_key"]:
        events = _events(config, datetime.fromtimestamp(row["starts"]).date())
        if sum(_key(e) == row["calendar_key"] for e in events) != 1:
            raise DocumentError("The calendar event changed. Check the new time before continuing.")


def prepare(tool, args):
    if args["action"] == "invalid" or not tool.config.get("privacy", "local_only", default=True):
        raise DocumentError(HELP)
    current = now()
    rows = tool.memory.meeting_preps(args["session"], current.timestamp())
    if args["action"] == "prepare":
        _prepare(tool, args, current, rows)
        return
    if args.get("starts"):
        rows = [r for r in rows if r["starts"] == args["starts"]]
    if args.get("day"):
        day = current.date() + timedelta(days=args["day"] == "tomorrow")
        rows = [r for r in rows if datetime.fromtimestamp(r["starts"]).date() == day]
    if args.get("clock"):
        rows = [r for r in rows if _at(datetime.fromtimestamp(r["starts"]).date(), args["clock"]).timestamp() == r["starts"]]
    if args["action"] == "status":
        args["status"] = " ".join(_status(tool, row) for row in rows) or "No upcoming meeting prep in this session."
        return
    if len(rows) != 1:
        raise DocumentError('Specify one upcoming meeting, for example "resume meeting prep tomorrow at 3 pm".')
    row = rows[0]
    if args.setdefault("row", row) != row or args.get("draft_id", row["draft_id"]) != row["draft_id"]:
        raise DocumentError(CHANGED)
    if args["action"] == "reset":
        alert = tool.memory.meeting_alert(row["reminder_id"]) if row["reminder_id"] else None
        if alert and not alert[1] and not alert[2]:
            raise DocumentError('A reminder is pending. Say "cancel meeting reminder" before resetting this prep.')
        return
    if args["action"] == "cancel":
        alert = tool.memory.meeting_alert(row["reminder_id"])
        if not alert or alert[1] or alert[2] or args.setdefault("alert", alert) != alert:
            raise DocumentError("No matching pending meeting reminder. Check meeting prep again.")
        return
    if args["action"] == "read":
        draft = tool.memory.draft(args["session"], row["name"])
        if not draft or draft["id"] != row["draft_id"]:
            raise DocumentError(CHANGED)
        args["status"] = draft["body"]
        return
    check_calendar(tool.config, row)
    draft = tool.memory.draft(args["session"], row["name"])
    if not draft or draft["id"] != row["draft_id"]:
        raise DocumentError(CHANGED)
    if args["action"] == "finish":
        if row["completed"] >= len(STEPS):
            raise DocumentError("Meeting checklist complete.")
        return
    if args["action"] != "notepad" and (row["reminder_id"] or not row["lead"]):
        if args.get("action") == "remind":
            raise DocumentError(CHANGED)
        args["status"] = _status(tool, row)
        return
    sources = None
    if row["source_revision"] is not None:
        _, docs = tool.memory.document_access(args["session"])
        sources = document_summary.Sources(row["source_revision"], tuple(docs), None)
        sources.check(tool.memory, args["session"], tool.root)
    if args["action"] == "notepad":
        args["name"] = row["name"]
        args["sources"] = sources
        return
    args["due"] = row["starts"] - row["lead"] * 60
    if args["due"] <= current.timestamp():
        raise DocumentError("The reminder time has passed. No reminder scheduled. Your brief is still saved.")


def describe(args):
    if args["action"] == "prepare":
        extra = f' I will ask separately about a reminder {args["lead"]} minutes before.' if args["lead"] else ""
        origin = " from your local calendar" if args["calendar_key"] else ""
        return (f'save this private brief and checklist as "{args["name"]}" for the meeting{origin}?{extra}\n'
                f'{args["body"]}\nSave this preparation')
    row = args["row"]
    if args["action"] == "reset":
        return f'reset checklist progress and meeting tracking for {_when(row["starts"])} while keeping the private draft'
    if args["action"] == "cancel":
        return f'cancel only reminder #{row["reminder_id"]} for {_when(args["alert"][0])} and keep your brief'
    if args["action"] == "finish":
        return f'mark step {row["completed"] + 1} complete for {_when(row["starts"])}? {STEPS[row["completed"]]}. Confirm'
    return (f'schedule a local reminder for {_when(args["due"])}, {row["lead"]} minutes before '
            f'the meeting on {_when(row["starts"])}? Notification text will be "{_label(row)}". Schedule it')


def _label(row):
    return "Review meeting prep for " + _when(row["starts"])


def run(tool, args):
    prepare(tool, args)
    if "status" in args:
        return ToolResult(True, args["status"])
    if args["action"] == "prepare":
        sources = args.get("sources")
        saved = tool.memory.save_meeting(args["session"], args["starts"], args["name"], args["body"],
                                         args["calendar_key"], sources.revision if sources else None, args["lead"])
        if not saved:
            raise DocumentError(CHANGED)
        return ToolResult(True, f'Saved "{args["name"]}" with discussion points and a three-step checklist.',
                          {"draft_id": saved})
    row = args["row"]
    if args["action"] == "notepad":
        return ToolResult(True, "Meeting brief ready.", {"draft_id": row["draft_id"]})
    action = "remind" if args["action"] == "resume" else args["action"]
    if not tool.memory.update_meeting(row, action, alert_text=_label(row), expected_alert=args.get("alert")):
        raise DocumentError(CHANGED)
    if action == "reset":
        return ToolResult(True, "Meeting tracking reset. Drafts are unchanged. You can prepare a fresh brief.")
    if action == "finish":
        done = row["completed"] + 1
        return ToolResult(True, f"{done} of {len(STEPS)} complete. " +
                          ("Next, " + STEPS[done] + "." if done < len(STEPS) else "Meeting checklist complete."))
    if action == "cancel":
        return ToolResult(True, "Meeting reminder cancelled. Your brief and checklist are unchanged.")
    return ToolResult(True, f'Local reminder scheduled for {_when(args["due"])}. Say "show meeting prep" for progress.')
