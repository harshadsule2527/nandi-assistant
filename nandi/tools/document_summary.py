"""Extract a short, cited brief from the current session's approved documents."""

from collections import Counter
from dataclasses import dataclass
import math
import os
import re

from ..redact import MASK, has_secret
from . import document_drafts
from .base import ToolResult
from .document_text import DocumentError, _terms, read_file


HELP = ('Try "summarize my approved documents about delivery as brief.md and put it in Notepad" '
        'or "summarize document notes.txt".')
CHANGED = "The approved documents or plan changed. Please review a fresh summary."
_START = re.compile(r"^(?:summari[sz]e|(?:prepare|make|write|create|give me) (?:a )?"
                    r"(?:short )?summary (?:from|of)) (?:all )?(?:(?:my|the) )?"
                    r"(?:(?:approved|indexed) )?(documents?)\b", re.I)
_TO_APP = re.compile(r"(?:,? (?:and |then |and then )?(?:put|insert|type|open|place|paste) "
                     r"(?:it|the draft|the summary) (?:in|into) (?:windows )?note ?pad"
                     r"| (?:in|into) (?:windows )?note ?pad)$", re.I)
_DRAFT = re.compile(r"(?:,? (?:and |then |and then )?(?:create|save|make) (?:it )?(?:as )?(?:a )?draft"
                    r"(?: (?:called|named|as))?| as (?:a )?draft(?: (?:called|named|as))?| as)"
                    r"(?: (.+?))?$", re.I)
_FACT = re.compile(r"\d|\b(?:must|shall|deadline|due|agreed|approved|required|decided|deliver|by|before|"
                   r"action|next|total|target|scheduled|भुगतान|तारीख)\b", re.I)


def match(text):
    t = text.strip().rstrip(".!?").strip()
    if spoken := re.fullmatch(r"mere (?:approved )?documents ki summary (?:ka )?(draft )?banao"
                              r"(?:,? (aur note ?pad (?:mein|me) likho))?", t, re.I):
        return {"op": "summary", "source": "", "topic": "", "plan": False, "name": "",
                "save": bool(spoken[1] or spoken[2]), "notepad": bool(spoken[2])}
    m = _START.match(t)
    if not m:
        return None
    rest = t[m.end():]
    app = _TO_APP.search(rest)
    if app:
        rest = rest[:app.start()].rstrip(", ")
    draft = _DRAFT.search(rest)
    name = ""
    if draft:
        name = draft[1] or ""
        rest = rest[:draft.start()].rstrip(", ")
    plan = rest.lower().endswith(" for my plan")
    if plan:
        rest = rest[:-len(" for my plan")]
    parts = re.split(r" about ", rest, maxsplit=1, flags=re.I)
    source, topic = parts[0].strip(), parts[1].strip() if len(parts) > 1 else ""
    if ((m[1].lower() == "document") != bool(source) or (len(parts) > 1 and (not topic or plan))
            or re.search(r"\b(?:and then|then|and (?:open|send|delete|upload|email|put|run|save))\b", topic, re.I)):
        return {"op": "summary", "invalid": True}
    if source:
        source = re.sub(r" dot (\w{1,6})$", r".\1", source, flags=re.I)
    return {"op": "summary", "source": source, "topic": topic.strip(), "plan": plan,
            "name": name, "save": bool(draft or app), "notepad": bool(app)}


@dataclass(frozen=True)
class Sources:
    """Only approval metadata travels with the draft to the second review."""
    revision: int
    names: tuple[str, ...]
    plan_version: int | None

    def check(self, memory, session, root):
        revision, docs = memory.document_access(session)
        if revision != self.revision:
            raise DocumentError(CHANGED)
        for name in self.names:
            if name not in docs:
                raise DocumentError(CHANGED)
            read_file(root, name, docs[name])
        if memory.document_access(session)[0] != revision:
            raise DocumentError(CHANGED)
        if self.plan_version is not None and memory.project_state(session)[0] != self.plan_version:
            raise DocumentError(CHANGED)


def _rank(units, query):
    """Prefer topic coverage, recurring terms and concrete facts. Preserve exact sentences."""
    rows, frequency = [], Counter()
    numbers = {w for w in query if w.isdigit()}
    for location, passage in units:
        for sentence in re.split(r"(?<=[.!?।])\s+(?=[^\d])", passage):
            if MASK in sentence or not sentence.isprintable():
                continue
            words = _terms(sentence)
            if not words or not numbers <= words or (query and not query.intersection(words)):
                continue
            frequency.update(words)
            rows.append((location, sentence, words))
            if len(rows) >= 1500:
                break
        if len(rows) >= 1500:
            break
    if not query:
        # A short heading is less useful than a complete statement from the same file.
        statements = [row for row in rows if _FACT.search(row[1]) or len(row[1].split()) >= 4]
        rows = statements or rows

    def score(row):
        _, text, words = row
        central = sum(math.log(frequency[w]) for w in words) / math.sqrt(len(words))
        return (len(query & words), len(words) >= 3, bool(_FACT.search(text)), central, len(words) <= 35)

    return sorted(rows, key=score, reverse=True)[:12]


def _extract(tool, args, docs, sources, topic, *, meeting=False):
    query = _terms(topic)
    if topic and not query:
        if meeting:
            return ""
        raise DocumentError("Choose a more specific summary topic.")
    notices = []
    ranked = []
    for name in sources.names:
        units = tool._read_passages(args["session"], sources.revision, name, docs[name], notices)
        ranked.append((name, _rank(units, query)))
    # Give every matching source a turn before repeating one, within a short voice preview.
    ranked.sort(key=lambda pair: len(pair[1][0][2] & query) if pair[1] else -1, reverse=True)
    seen, hits = set(), []
    remaining = 540 if args.get("voice_summary") else 1450
    if meeting and args.get("voice_summary"):
        remaining = 250
    for index in range(12):
        for name, rows in ranked:
            if index >= len(rows) or len(hits) >= 5:
                continue
            location, sentence, _ = rows[index]
            cost = len(name) + len(location) + len(sentence) + 12
            if sentence.casefold() in seen or (hits and cost > remaining):
                continue
            seen.add(sentence.casefold())
            hits.append((name, location, sentence))
            remaining -= cost
    if not hits:
        if meeting:
            return ""
        raise DocumentError("No matching passages available for this summary. Try another topic or document.")
    title = "Document summary"
    if topic:
        title = ("Current step" if args["plan"] else "Summary") + " — " + topic
    lines = [] if meeting else [title, ""]
    for name, location, sentence in hits:
        lines.append(f'- “{sentence}” ({name}, {location})')
    if notices or any("OCR line" in location for _, location, _ in hits):
        lines.append("\nCheck scanned text against the original. Some pages may be incomplete.")
    count = len({name for name, _, _ in hits})
    if count != len(sources.names):
        lines.append(f"\nSelected passages from {count} of {len(sources.names)} documents.")
    return document_drafts._body("\n".join(lines))


def prepare(tool, args, docs):
    if args.get("invalid") or not tool.config.get("privacy", "local_only", default=True):
        raise DocumentError(HELP)
    session = args["session"]
    if args["save"]:
        if not args["name"]:
            used = {name for name, _ in tool.memory.draft_summary(session)}
            name = "summary.md"
            suffix = 2
            while name in used:
                name = f"summary-{suffix}.md"
                suffix += 1
            args["name"] = name
        args["name"] = document_drafts._name(args["name"])
        if tool.memory.draft(session, args["name"].casefold()):
            raise DocumentError("That draft already exists. Choose a different summary name.")
    if "sources" in args:
        args["sources"].check(tool.memory, session, tool.root)
        return
    names = tuple(docs)
    if args["source"]:
        names = tuple(n for n in docs if os.path.normcase(n) == os.path.normcase(args["source"]))
        if len(names) != 1:
            raise DocumentError('Use one exact approved filename from "list my documents".')
    plan_version = None
    topic = args["topic"]
    if args["plan"]:
        plan_version, active, projects = tool.memory.project_state(session)
        project = projects.get(active, {})
        topic = next((t["text"] for t in project.get("tasks", []) if not t["done"]), None)
        if not project.get("plan") or not topic:
            raise DocumentError("Choose a plan with an open step first.")
    if len(topic) > 300 or has_secret(topic) or (topic and not topic.isprintable()):
        raise DocumentError("Use a short summary topic without secrets.")
    sources = Sources(args["revision"], names, plan_version)
    body = _extract(tool, args, docs, sources, topic)
    sources.check(tool.memory, session, tool.root)
    args.update(sources=sources, body=body)


def describe(args):
    follow = " I'll ask separately before entering it in Notepad." if args["notepad"] else ""
    return (f'save this cited summary as private draft "{args["name"]}"?{follow}\n'
            f'{args["body"]}\nSave this draft')


def run(tool, args):
    sources = args["sources"]
    sources.check(tool.memory, args["session"], tool.root)
    if not args["save"]:
        return ToolResult(True, args["body"])
    name = args["name"]
    saved = tool.memory.save_draft(args["session"], name.casefold(), None, "summary", args["body"],
                                   source_revision=sources.revision, plan_revision=sources.plan_version)
    if not saved:
        raise DocumentError(CHANGED)
    return ToolResult(True, f'Saved private draft "{name}", version 1.', {"draft_id": saved})
