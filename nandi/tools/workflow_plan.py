"""Translate an explicit sequence of user requests to bounded local operations."""

from datetime import datetime, timedelta
import re

from ..redact import has_secret
from . import document_drafts, document_summary, meeting_prep
from .document_text import DocumentError, EXTENSIONS


HELP = ('Use two to six supported steps. Try "start a workflow to index document notes.md, '
        'then summarize it as brief.md, then put it in Notepad".')
_PREFIX = re.compile(r"(?:(?:start|run|create|make|build|plan) (?:a |my |the )?)?(?:local )?workflow\b"
                     r"(?: for| to| with steps)?[,: ]*", re.I)
_IMPLICIT = re.compile(r"(?:index document |summari[sz]e (?:my |the |approved )*documents?\b|"
                       r"(?:show|list|check) (?:my |the )?(?:plan|reminders|documents|calendar|schedule)\b|"
                       r"prepare for my meeting\b)", re.I)
_NEXT = re.compile(r",? (?:and )?then[,:]? ", re.I)
_BRIEF = re.compile(r"(?:prepare|create|make) (?:a |my )?brief from (.+)", re.I)
_CONTROL = re.compile(r"(show|review|resume|continue|retry|cancel|stop|clear) (?:my |the |this )?workflow"
                      r"(?: status)?", re.I)
_SIMPLE = {
    "list_docs": r"(?:list|show) (?:my )?(?:approved )?documents",
    "list_alerts": r"(?:list|show|check) (?:my )?reminders",
    "show": r"(?:show|review) (?:my )?plan",
    "resources": r"(?:find|show) (?:my )?plan resources",
    "schedule": r"(?:check|review) (?:my )?plan schedule",
    "start": r"start (?:my |the )?next (?:plan )?step",
}
_PUT = re.compile(r"(?:put|paste|insert|type) (?:it|the (?:summary|brief|draft)) (?:in|into) note ?pad", re.I)
_TIME = rf"(?:in [1-9]\d{{0,3}} (?:minutes?|hours?)|(?:today|tomorrow) at {meeting_prep._CLOCK})"


def candidate(text):
    return (bool(re.search(r"\b(?:workflow|brief from)\b", text, re.I)) or
            ("then" in text.lower() and bool(_IMPLICIT.search(text))))


def prerequisites(steps, approved):
    """A named brief may need a source approval. Only inspect the session catalog here."""
    available = {name.casefold() for name in approved}
    planned = []
    for step in steps:
        if step["kind"] == "index":
            available.add(step["file"].casefold())
        if step.get("needs_source") and step["source"].casefold() not in available:
            name = step["source"]
            planned.append(dict(kind="index", file=name, label=f'Index local document "{name}" for this brief'))
            available.add(name.casefold())
        if step["kind"] == "notepad":
            step = _handoff(len(planned))
        planned.append(step)
    return planned


def _handoff(number):
    return dict(kind="notepad", label=f"Put the saved draft from step {number} in empty Notepad")


def _brief(goal, steps, now):
    """Infer the draft, optional handoff and alert from a single brief request."""
    parts = re.split(r",? and (?=remind me )", goal, maxsplit=1, flags=re.I)
    source = parts[0]
    editor = re.search(r"(?:,? and put it)? in note ?pad$", source, re.I)
    if editor:
        source = source[:editor.start()]
    if not re.match(r"(?:document |(?:my |the )?(?:approved )?documents\b)", source, re.I):
        raise ValueError
    summary = _parse("Summarize " + source + " as a draft", steps, now)
    if not summary["save"] or summary["name"]:
        raise ValueError
    summary["needs_source"] = bool(summary["source"])
    steps.append(summary)
    if editor:
        steps.append(_parse("put it in Notepad", steps, now))
    if len(parts) == 2:
        steps.append(_parse(parts[1], steps, now))


def _alert(text, now):
    if m := re.fullmatch(rf"remind me ({_TIME}) to (.+)", text, re.I):
        when, task = m[1].lower(), m[2]
    elif m := re.fullmatch(rf"remind me to (.+?) ({_TIME})", text, re.I):
        task, when = m[1], m[2].lower()
    else:
        return None
    if when.startswith("in "):
        _, amount, unit = when.split()
        minutes = int(amount) * (60 if unit.startswith("hour") else 1)
        if minutes > 1440:
            raise ValueError
        due = now + timedelta(minutes=minutes)
    else:
        day, clock = when.split(" at ")
        due = meeting_prep._at(now.date() + timedelta(days=day == "tomorrow"), clock)
    if due <= now or len(task) > 180:
        raise ValueError
    return dict(kind="alert", due=due.timestamp(), task=task,
                label=f'Remind you to {task} on {due:%d %b %Y at %H:%M:%S}')


def _file(name):
    name = re.sub(r" dot (\w+)$", r".\1", name, flags=re.I)
    if not re.fullmatch(r"[\w][\w .()-]{0,120}\.\w+", name) or "." + name.rsplit(".", 1)[1].lower() not in EXTENSIONS:
        raise ValueError
    return name


def _parse(text, steps, now):
    for kind, pattern in _SIMPLE.items():
        if re.fullmatch(pattern, text, re.I):
            return dict(kind=kind, label=text)
    if m := re.fullmatch(r"(?:show|check) (?:my )?(?:calendar|schedule)( conflicts)? (today|tomorrow)", text, re.I):
        return dict(kind="calendar", day=m[2].lower(), conflicts=bool(m[1]), label=text)
    if m := re.fullmatch(r"index document (.+)", text, re.I):
        return dict(kind="index", file=_file(m[1]), label=text)
    if m := re.fullmatch(r"search (?:my )?documents for (.{1,160})", text, re.I):
        return dict(kind="search", query=m[1], label=text)
    if _PUT.fullmatch(text):
        if not steps or steps[-1]["kind"] not in {"summary", "meeting"}:
            raise ValueError
        previous = steps[-1]
        if previous["kind"] == "summary" and not previous["save"]:
            previous.update(save=True, label=previous["label"] + " and save a private draft")
        return _handoff(len(steps))
    reference = None
    if m := re.fullmatch(r"summari[sz]e (?:it|that document)( .*)?", text, re.I):
        if not steps or steps[-1]["kind"] != "index":
            raise ValueError
        # A filename can itself contain words like "as" and "about".
        reference = steps[-1]["file"]
        text = "summarize document source.md" + (m[1] or "")
    if summary := document_summary.match(text):
        if summary.get("invalid") or summary["notepad"]:
            raise ValueError
        if reference:
            if summary["source"] != "source.md":
                raise ValueError
            summary["source"] = reference
            text = text.replace("source.md", f'"{reference}"', 1)
        if summary["source"]:
            summary["source"] = _file(summary["source"])
        if summary["name"]:
            summary["name"] = document_drafts._name(summary["name"])
        return dict(kind="summary", label=text, **{k: summary[k] for k in ("source", "topic", "plan", "save", "name")})
    if meeting := meeting_prep.match(text):
        if meeting.get("action") != "prepare" or not meeting["clock"] or meeting["lead"]:
            raise ValueError
        at = meeting_prep._at(now.date() + timedelta(days=meeting["day"] == "tomorrow"), meeting["clock"])
        if at <= now:
            raise ValueError
        return dict(kind="meeting", label=text, **{k: meeting[k] for k in ("day", "clock", "topic", "docs")})
    if alert := _alert(text, now):
        return alert
    raise ValueError


def match(text):
    text = text.strip().rstrip(".!?")
    if m := _CONTROL.fullmatch(text):
        action = m[1].lower()
        op = "status" if action in {"show", "review"} else "cancel" if action in {"stop", "cancel", "clear"} else "step"
        return {"op": op}
    prefix = _PREFIX.match(text)
    if not prefix and not _BRIEF.match(text) and not (_IMPLICIT.match(text) and _NEXT.search(text)):
        return None
    request = text[prefix.end():] if prefix else text
    if len(request) > 1200 or not request.isprintable() or has_secret(request):
        return {"op": "invalid"}
    # Preserve the standalone summary tool's existing two-part phrasing.
    parts = _NEXT.split(request)
    if not prefix and len(parts) == 2 and _PUT.fullmatch(parts[1]):
        if (summary := document_summary.match(request)) and summary.get("notepad"):
            return None
    now = datetime.now()
    steps = []
    for part in parts:
        if len(steps) >= 6:
            return {"op": "invalid"}
        try:
            if goal := _BRIEF.fullmatch(part.strip()):
                _brief(goal[1], steps, now)
                continue
            part = part.strip()
            handoff = re.search(r",? and (?:put|paste|insert) (?:it|the summary) (?:in|into) note ?pad$", part, re.I)
            if handoff and re.match(r"summari[sz]e ", part, re.I):
                steps.append(_parse(part[:handoff.start()], steps, now))
                part = "put it in Notepad"
            step = _parse(part, steps, now)
        except (ValueError, DocumentError):
            return {"op": "invalid", "number": len(steps) + 1}
        steps.append(step)
    if len(steps) > 6 or any(step in steps[:i] for i, step in enumerate(steps)):
        return {"op": "invalid"}
    if len(steps) < 2 and not _BRIEF.match(request):
        return {"op": "invalid"}
    return {"op": "create", "steps": steps, "day": now.date().isoformat()}
