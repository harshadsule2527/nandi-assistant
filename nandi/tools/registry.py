"""Tool registry + dispatch.

``dispatch`` returns the first tool whose ``match`` claims the text, together
with the parsed args, or None if no tool applies. ``function_specs`` and
``resolve_call`` serve model-driven calling: the model sees every tool's
functions and its calls are mapped back to (tool, args).
"""

from __future__ import annotations

import re

from .base import Tool
from .personal_memory import personal_candidate
from .task_plan import plan_candidate
from .documents import document_candidate
from .desktop_workspace import desktop_candidate
from .file_organizer import organizer_candidate
from .. import hinglish

_POLITE_LEAD = re.compile(
    r"^\s*(?:(?:hey|hi|ok|okay|so|and|now|nandi)[\s,]+)*"
    r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+|kindly\s+|just\s+)*"
    r"|i\s+(?:want|need)\s+you\s+to\s+|i(?:'d|\s+would)\s+like\s+you\s+to\s+"
    r"|(?:please|kindly|just)\s+)+",
    re.IGNORECASE,
)
_POLITE_TAIL = re.compile(
    r"(?:[\s,]+(?:for\s+me|please|thanks|thank\s+you|right\s+now|now))+\s*[.!?]*\s*$",
    re.IGNORECASE,
)


def strip_politeness(text: str) -> str:
    """"Can you please open notepad for me?" -> "open notepad"."""
    bare = _POLITE_LEAD.sub("", text.replace("’", "'"), count=1)
    bare = _POLITE_TAIL.sub("", bare, count=1)
    return bare.strip().rstrip(".!?").strip()


# How speech starts a command: "uh do one thing now open uh youtube", "now open Gmail",
# "no, I said open chrome". These turns went to the model (3-9 s to the first word on
# 2026-12-16, behind the claim check's retry) when "open chrome" alone takes the fast path.
_FILLER_LEAD = re.compile(
    r"^\s*(?:(?:uh+|um+|hmm+|okay|ok|so|and|now|then|alright|nandi|do\s+one\s+thing"
    r"|(?:no[\s,]+)?i\s+said)\b[\s,.]*)+",
    re.IGNORECASE)
_FILLER_WORDS = re.compile(r"\b(?:uh+|um+)\b[\s,]*", re.IGNORECASE)


def private_command(text: str) -> str:
    """Strip only leading politeness and fillers. Preserve names and quoted content."""
    bare = _POLITE_LEAD.sub("", text, count=1)
    return _POLITE_LEAD.sub("", _FILLER_LEAD.sub("", bare, count=1), count=1)


def strip_fillers(text: str) -> str:
    """"uh do one thing now open uh youtube" -> "open youtube"."""
    bare = _FILLER_LEAD.sub("", text, count=1)
    return " ".join(_FILLER_WORDS.sub(" ", bare).split()).strip()


def _candidates(text: str) -> list[str]:
    """``text``, then its bare command(s), for the fast path."""
    if hinglish.negated_action(text):
        return []
    local = hinglish.command(text)
    if local:
        return [local]
    out = [text]
    for bare in (strip_politeness(text), strip_politeness(strip_fillers(text))):
        if bare and bare not in out:
            out.append(bare)
    return out


class ToolRegistry:
    def __init__(self, tools: list[Tool] | None = None):
        self._static: list[Tool] = list(tools or [])
        self._providers: list = []

    @property
    def tools(self) -> list[Tool]:
        """Registered tools plus whatever the providers currently offer (MCP tools
        follow their servers connecting and reconnecting)."""
        out = list(self._static)
        for provider in self._providers:
            try:
                out.extend(provider())
            except Exception:  # noqa: BLE001 - a broken provider must not hide the other tools
                import logging
                logging.getLogger("nandi.tools").exception("tool provider failed")
        return out

    def register(self, tool: Tool) -> None:
        self._static.append(tool)

    def provider_status(self) -> dict[str, str]:
        """Include disconnected MCP servers, whose tools are absent from the registry."""
        states = {}
        for provider in self._providers:
            status = getattr(provider, "status", None)
            if callable(status):
                states.update(status())
        return states

    def add_provider(self, provider) -> None:
        """``provider()`` returns a list of tools, asked afresh each time."""
        self._providers.append(provider)

    def names(self) -> list[str]:
        return [t.name for t in self.tools]

    def private_request(self, text: str) -> tuple[Tool, dict] | None:
        """Claim saved text before embedded commands or reminder times are parsed."""
        personal = personal_candidate(text)
        plan = plan_candidate(text)
        # Claim the entire sequence before a constituent tool can match its first clause.
        if plan:
            workflow = next((t for t in self._static if t.name == "workflow"), None)
            if workflow and (request := workflow.match(private_command(text))):
                return workflow, request
        documents = document_candidate(text)
        desktop = desktop_candidate(text)
        organizer = organizer_candidate(text)
        if not any((personal, plan, documents, desktop, organizer)) and not re.search(
                         r"\b(?:projects?|routines?|usually|usual work time|aam taur)\b"
                         r"|\b(?:check[ -]?ins?|follow[ -]?ups?|proactive assistance)\b"
                         r"|\b(?:focus\s+session|work|working|interrupted|back|kaam|main\s+kya|main\s+wapas)\b"
                         r"|what should i work on next|correct\s+(?:my\s+)?(?:memory|saved\s+fact)",
                         text, re.I):
            return None
        bare = _POLITE_LEAD.sub("", text, count=1)
        for tool in self._static:
            if ((tool.name == "personal_memory" and personal) or (tool.name == "task_plan" and plan)
                    or (tool.name == "documents" and documents) or (tool.name == "desktop_workspace" and desktop)
                    or (tool.name == "file_organizer" and organizer)):
                args = tool.match(private_command(text))
            elif tool.name in {"projects", "correct_memory", "routines", "work_context", "smart_check_in"}:
                args = tool.match(bare)
            else:
                continue
            if args is not None:
                return tool, args
        return None

    def dispatch(self, text: str) -> tuple[Tool, dict] | None:
        # Spoken requests come wrapped in politeness ("can you please open
        # notepad for me?") and fillers ("uh, now open notepad"); try the bare
        # command too, so they take the fast path instead of depending on the
        # model to call the tool.
        if private := self.private_request(text):
            return private
        tools = self.tools
        # Recognise preference settings before a bad value can be parsed as a command.
        if "reply " in text.lower():
            for tool in tools:
                if tool.name == "reply_preferences":
                    args = tool.match(text) or tool.match(strip_politeness(text))
                    if args is not None:
                        return tool, args
        # A bookmark can quote another command. Keep its text out of action parsers.
        if "save my place" in text.lower():
            for tool in tools:
                if tool.name == "checkpoint":
                    args = tool.match(text) or tool.match(strip_politeness(text))
                    if args is not None:
                        return tool, args
        # Keep the spoken task separate from its explicit time through confirmation.
        if request := hinglish.reminder(text):
            if request.question:
                return None
            for tool in tools:
                if tool.name == "reminders":
                    return tool, {"op": "create", "body": request.body,
                                  "task": request.task, "when": request.when}
            return None
        for candidate in _candidates(text):
            for tool in tools:
                if tool.name in {"projects", "correct_memory", "work_context", "smart_check_in", "personal_memory",
                                 "task_plan", "documents", "desktop_workspace", "file_organizer", "workflow"}:
                    continue  # Never normalize or translate the user's saved text.
                args = tool.match(candidate)
                if args is not None:
                    return tool, args
        return None

    def lookup_first(self, text: str) -> tuple[str, dict] | None:
        """The (function, arguments) call to make before the model answers ``text``, if a
        tool asks for one (see ``Tool.lookup_first``)."""
        tools = self.tools
        for candidate in _candidates(text):
            for tool in tools:
                call = tool.lookup_first(candidate)
                if call is not None and self.resolve_call(*call) is not None:
                    return call
        return None

    def function_specs(self) -> list[dict]:
        return [spec for tool in self.tools for spec in tool.functions()]

    def resolve_call(self, function: str, arguments: dict) -> tuple[Tool, dict] | None:
        """Map a model function call to (tool, args), or None if unknown/invalid."""
        for tool in self.tools:
            if any(s["function"]["name"] == function for s in tool.functions()):
                args = tool.args_for(function, arguments or {})
                return (tool, args) if args is not None else None
        return None
