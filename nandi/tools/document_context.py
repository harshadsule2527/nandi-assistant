"""Explicit, one-answer context. Only reviewed fields go to the local model."""

import re

from ..redact import has_secret
from .document_text import DocumentError
from .personal_memory import RECORD_IDS, advice_records, record_ids


_PROJECT = r"(?:my |the )?(?:current |active )?project"
_PERSONAL = r"(?:my )?personal memor(?:y|ies)"
_START = re.compile(rf"\b(?:using|with)\s+(?={_PROJECT}\b|{_PERSONAL}\b)", re.I)
_SELECTOR = re.compile(
    rf"(?:(?P<project>{_PROJECT})\b(?: and (?={_PERSONAL}\b))?)?"
    rf"(?:{_PERSONAL} (?P<ids>{RECORD_IDS}))?"
    r"(?=$|[,:]|\s+(?:what|how|which|why|when|where|should|can|does|is|do|help|suggest|explain)\b)", re.I)


def select(question, default):
    """Accept a leading or trailing scope, leaving the user's actual question separate."""
    start = _START.search(question)
    if not start:
        return {"question": question or default}
    scope = _SELECTOR.match(question, start.end())
    if not scope or not any(scope.groups()) or _START.search(question, scope.end()):
        return {"context_error": True, "question": default}
    before = question[:start.start()].strip(" ,:")
    after = question[scope.end():].strip(" ,:")
    if before and after:
        return {"context_error": True, "question": default}
    ids = record_ids(scope["ids"] or "")
    return {"question": before or after or default, "project": bool(scope["project"]), "ids": ids}


def prepare(memory, args):
    if args.get("context_error"):
        raise DocumentError('Try ending the question with "using my current project and personal memory 1".')
    session = args["session"]
    lines = []
    if args.get("project"):
        version, active, projects = memory.project_state(session)
        if args.setdefault("project_revision", version) != version:
            raise DocumentError("Your project changed. Ask again to review the new details.")
        project = projects.get(active)
        if not project:
            raise DocumentError("Choose an active project first.")
        lines.append("Project " + project["name"])
        if project.get("goal") and project["goal"] != project["name"]:
            lines.append("Goal " + project["goal"])
        task = next((t["text"] for t in project["tasks"] if not t["done"]), None)
        if task:
            lines.append("Next task " + task)
    if args.get("ids"):
        version, entries = memory.personal_state(session)
        if args.setdefault("personal_revision", version) != version:
            raise DocumentError("Your personal memory changed. Ask again to review the new details.")
        try:
            lines.extend(advice_records(entries, args))
        except ValueError as exc:
            raise DocumentError(str(exc)) from None
    if any(has_secret(s) or not s.isprintable() for s in lines) or sum(map(len, lines)) > 1200:
        raise DocumentError("Choose a shorter selection without secrets.")
    if args.setdefault("context", lines) != lines:
        raise DocumentError("Your selected context changed. Please ask again.")


def review(args):
    parts = []
    if goal := args.get("count_goal"):
        rule, value, unit, label = goal
        return (f'Check the goal "{rule} {value} {unit} for {label}" locally. '
                f'Only the label "{label}" and metric "{unit}" go with the image. ')
    if args.get("previous"):
        parts.append(f'The previous question was "{args["previous"]}".')
    if args.get("context"):
        parts.append("For this answer only, include " + ". ".join(args["context"]).rstrip(".") + ".")
    return " ".join(parts) + " " if parts else ""
