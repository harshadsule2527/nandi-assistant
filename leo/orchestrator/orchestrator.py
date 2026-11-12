"""Leo's orchestrator.

For each turn it: (1) tries the tool registry's fast path — if a tool's
pattern claims the text, runs it (through the permission gate) and returns its
result; otherwise (2) lets the model handle the turn with function calling: it
can answer directly or call tools (open apps/files, write documents, manage
files, ...), see their results and chain further calls, up to
``[agent] max_steps``. Model-requested calls go through exactly the same
validate / confirmation / audit path as the fast path. Backends without tool
support get (3) a plain chat turn.

This is the one place routing lives, so later phases can add real intent
classification and agent dispatch here without touching clients or models.

Confirmation flow: when a tool's action class is on the confirmation list,
Leo asks "Should I ...? Say yes or no." and parks the action per session. The
next turn resolves it: yes runs it, no cancels it, anything else drops it and
is handled as a normal turn. Parked actions expire after
``[tools] confirm_timeout_secs``. Every tool action is written to the audit log.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Iterator

from ..logging_setup import get_logger
from ..memory import MemoryStore
from ..models.base import Message, ModelBackend, ToolCall
from ..tools.base import Tool

log = get_logger("leo.orchestrator")

AGENT_GUIDE = (
    "You can act on the user's Windows PC with the provided tools. When the user asks you to DO "
    "something on the PC (open an app, file or folder; write or draft text into Notepad or another "
    "app; create, copy, move or delete files; set reminders; run a command), call the matching tool "
    "instead of telling them how to do it. When asked to write something 'in' an app, use "
    "write_document with the complete text. Never claim you did something unless a tool result says "
    "it succeeded; if a tool fails, say so briefly. For questions and conversation, answer without "
    "tools. After tools run, reply in one short sentence."
)

# Small models sometimes write a tool call as text instead of a real call.
_TAGGED_JSON = re.compile(r"<tool_call>\s*(?P<json>\{.*\})\s*</tool_call>", re.DOTALL)
_XML_CALL = re.compile(r"<function=(?P<name>[\w-]+)>(?P<body>.*?)(?:</function>|$)", re.DOTALL)
_XML_PARAM = re.compile(r"<parameter=(?P<key>[\w-]+)>\s*(?P<val>.*?)\s*</parameter>", re.DOTALL)


def _parse_text_tool_call(text: str, names: set[str]) -> ToolCall | None:
    """Recover a tool call the model wrote as text (JSON or qwen XML style)."""
    s = text.strip()
    m = _TAGGED_JSON.search(s)
    candidate = m.group("json") if m else s
    if candidate.startswith("{"):
        try:
            obj = json.loads(candidate)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            name = obj.get("name") or obj.get("function", {}).get("name")
            args = obj.get("arguments", obj.get("parameters", {}))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            if name in names and isinstance(args, dict):
                return ToolCall(name, args)
    m = _XML_CALL.search(s)
    if m and m.group("name") in names:
        args = {p.group("key"): p.group("val") for p in _XML_PARAM.finditer(m.group("body"))}
        return ToolCall(m.group("name"), args)
    return None


class _AgentUnavailable(Exception):
    """The backend can't do function calling (raised before anything was output)."""

# A confirmation must be the WHOLE utterance ("yes", "okay, go ahead"), never
# just its first word: "Okay, what about my reminders" is not a yes.
_YES_RE = re.compile(
    r"(?:(?:yes|yeah|yep|yup|sure|ok|okay|confirm|confirmed|do it|go ahead|go for it)\s*)+")
_NO_RE = re.compile(
    r"(?:(?:no|nope|nah|cancel it|cancel|stop|don'?t do it|do not do it|don'?t|do not"
    r"|never\s?mind|abort)\s*)+")
_ANSWER_FILLER = {"please", "leo", "thanks", "thank", "you", "then", "just", "now"}


def _stream_words(text: str) -> Iterator[str]:
    """Yield text in word-sized chunks so tool output streams like model output."""
    for word in text.split(" "):
        yield word + " "


def _yes_no(text: str) -> str | None:
    """'yes' / 'no' if ``text`` answers a confirmation question, else None."""
    words = re.sub(r"[^a-z' ]+", " ", text.lower().replace("’", "'")).split()
    t = " ".join(w for w in words if w not in _ANSWER_FILLER)
    if _YES_RE.fullmatch(t):
        return "yes"
    if _NO_RE.fullmatch(t):
        return "no"
    return None


@dataclass
class _Pending:
    tool: Tool
    args: dict
    action: str
    expires: float  # time.monotonic() deadline


class Orchestrator:
    def __init__(self, config, backend: ModelBackend, memory: MemoryStore,
                 registry=None, permissions=None, ltm=None, audit=None):
        self.config = config
        self.backend = backend
        self.memory = memory
        self.registry = registry
        self.permissions = permissions
        self.ltm = ltm
        self.audit = audit
        self.confirm_timeout = float(config.get("tools", "confirm_timeout_secs", default=60))
        self._pending: dict[str, _Pending] = {}
        self.persona = config.get("app", "persona", default="You are Leo, a helpful assistant.")
        self.context_turns = int(config.get("memory", "context_turns", default=12))
        self.ltm_k = int(config.get("memory", "ltm", "top_k", default=4))
        self.ltm_min = float(config.get("memory", "ltm", "min_score", default=0.15))
        self.agent_enabled = bool(config.get("agent", "enabled", default=True))
        self.agent_max_steps = int(config.get("agent", "max_steps", default=4))
        self.agent_temperature = float(config.get("agent", "temperature", default=0.3))
        self.agent_num_predict = int(config.get("agent", "num_predict", default=1500))
        self._tools_broken = False  # set if the model rejects function calling

    def _recall(self, text: str) -> list[str]:
        """Fetch relevant long-term memories to ground a chat reply."""
        if self.ltm is None:
            return []
        try:
            return [h.text for h in self.ltm.search(text, k=self.ltm_k, min_score=self.ltm_min)]
        except Exception:  # noqa: BLE001 - recall must never break a turn
            log.exception("long-term memory recall failed")
            return []

    def warmup(self) -> None:
        """Warm the model backend so the first real reply isn't a cold load."""
        try:
            list(self.backend.generate([Message("user", "hi")]))
        except Exception as exc:  # noqa: BLE001 - warmup is best-effort
            log.debug("backend warmup failed: %s", exc)

    def classify_intent(self, text: str) -> str:
        """Name of the tool that would handle ``text``, else 'chat'."""
        if self.registry is not None:
            hit = self.registry.dispatch(text)
            if hit is not None:
                return hit[0].name
        return "chat"

    def handle_stream(self, user_text: str, session: str,
                      extra_system: str | None = None) -> Iterator[str]:
        """Handle one turn, yielding response chunks as they are produced.

        ``extra_system`` appends a one-off instruction to the system prompt for
        this turn (e.g. the voice loop asking for plain spoken-style replies).
        """
        # 0) A parked confirmation gets first claim on this turn.
        pending = self._pending.pop(session, None)
        if pending is not None:
            msg = self._resolve_pending(pending, user_text, session)
            if msg is not None:
                yield from self._tool_reply(session, user_text, msg)
                return

        # 1) Tool dispatch.
        if self.registry is not None:
            hit = self.registry.dispatch(user_text)
            if hit is not None:
                tool, args = hit
                yield from self._tool_reply(session, user_text, self._run_tool(tool, args, session))
                return

        # 2) Let the model decide: answer, or call tools.
        if self._agent_available():
            try:
                yield from self._agent_turn(user_text, session, extra_system)
                return
            except _AgentUnavailable:
                pass  # fall through to plain chat

        # 3) Plain chat via the model. Build context from history BEFORE persisting
        #    the current user turn, so the user message is not duplicated.
        log.info("turn", extra={"session": session, "intent": "chat"})
        system_text = self._system_text(user_text, extra_system)
        history = self.memory.recent(session, self.context_turns)
        messages = [Message("system", system_text), *history, Message("user", user_text)]
        self.memory.add(session, "user", user_text)

        chunks: list[str] = []
        for chunk in self.backend.generate(messages):
            chunks.append(chunk)
            yield chunk

        reply = "".join(chunks).strip()
        if reply:
            self.memory.add(session, "assistant", reply)

    def _system_text(self, user_text: str, extra_system: str | None, guide: str | None = None) -> str:
        system_text = self.persona
        if guide:
            system_text += "\n\n" + guide
        facts = self._recall(user_text)
        if facts:
            system_text += "\n\nRelevant things you remember about the user:\n" + \
                "\n".join(f"- {f}" for f in facts)
        if extra_system:
            system_text += "\n\n" + extra_system
        return system_text

    # -- model-driven tool calling ---------------------------------------------

    def _agent_available(self) -> bool:
        return (self.agent_enabled and not self._tools_broken and self.registry is not None
                and getattr(self.backend, "supports_tools", False)
                and bool(self.registry.function_specs()))

    def _stream_step(self, messages: list[dict], specs: list[dict]) -> Iterator[str | ToolCall]:
        """One model call. Streams text through, except text that looks like a
        tool call written out by hand, which is held back and parsed."""
        names = {s["function"]["name"] for s in specs}
        buf, passthrough = "", False
        for item in self.backend.generate_with_tools(messages, specs, temperature=self.agent_temperature,
                                                     num_predict=self.agent_num_predict):
            if isinstance(item, ToolCall) or passthrough:
                yield item
                continue
            buf += item
            head = buf.lstrip()
            if len(head) < 12 or head[0] in "{<[":
                continue  # not sure yet whether this is prose or a hand-written tool call
            passthrough = True
            yield buf
            buf = ""
        if buf:
            call = _parse_text_tool_call(buf, names)
            yield call if call is not None else buf

    def _agent_turn(self, user_text: str, session: str, extra_system: str | None) -> Iterator[str]:
        log.info("turn", extra={"session": session, "intent": "agent"})
        specs = self.registry.function_specs()
        history = self.memory.recent(session, self.context_turns)
        messages: list[dict] = [
            {"role": "system", "content": self._system_text(user_text, extra_system, AGENT_GUIDE)},
            *[m.as_dict() for m in history],
            {"role": "user", "content": user_text},
        ]
        said: list[str] = []      # everything the user saw/heard this turn
        output_started = False
        results: list[str] = []
        try:
            for _step in range(self.agent_max_steps):
                text, calls = [], []
                try:
                    for item in self._stream_step(messages, specs):
                        if isinstance(item, ToolCall):
                            calls.append(item)
                        else:
                            output_started = True
                            text.append(item)
                            said.append(item)
                            yield item
                except RuntimeError as exc:
                    if not output_started and not results and "tool" in str(exc).lower():
                        log.warning("model can't call tools (%s); using plain chat", exc)
                        self._tools_broken = True
                        raise _AgentUnavailable() from exc
                    raise
                if not calls:
                    return
                messages.append({"role": "assistant", "content": "".join(text),
                                 "tool_calls": [c.as_dict() for c in calls]})
                results = []
                for call in calls:
                    msg, parked = self._call_tool(call, session)
                    if parked:  # needs the user's yes/no first: ask, and end the turn here
                        question = (" " if said else "") + msg
                        said.append(question)
                        output_started = True
                        yield question
                        return
                    results.append(msg)
                    messages.append({"role": "tool", "content": msg, "tool_name": call.name})
            # Out of steps right after running tools: report their results as-is.
            if results:
                summary = (" " if said else "") + " ".join(results)
                said.append(summary)
                yield summary
        finally:
            reply = "".join(said).strip()
            if output_started or reply:
                self.memory.add(session, "user", user_text)
                if reply:
                    self.memory.add(session, "assistant", reply)

    def _call_tool(self, call: ToolCall, session: str) -> tuple[str, bool]:
        """Run one model-requested call. Returns (message, parked_for_confirmation)."""
        resolved = self.registry.resolve_call(call.name, call.arguments)
        if resolved is None:
            log.info("model made an unusable call", extra={"session": session, "tool": call.name})
            return (f"Error: {call.name} can't be used with {json.dumps(call.arguments)[:200]}. "
                    "Check the tool name and required arguments."), False
        tool, args = resolved
        msg = self._run_tool(tool, args, session)
        return msg, session in self._pending

    # -- tools ---------------------------------------------------------------

    def _tool_reply(self, session: str, user_text: str, msg: str) -> Iterator[str]:
        self.memory.add(session, "user", user_text)
        self.memory.add(session, "assistant", msg)
        yield from _stream_words(msg)

    def _audit(self, session: str, tool: Tool, action: str | None, args: dict,
               status: str, ok: bool | None = None, message: str = "") -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(session, tool.name, action, args, status, ok, message)
        except Exception:  # noqa: BLE001 - auditing must never break a turn
            log.exception("audit write failed")

    def _needs_confirmation(self, action: str | None) -> bool:
        if not action:
            return False
        # No permission gate wired => fail safe and confirm anything classed.
        return self.permissions is None or self.permissions.requires_confirmation(action)

    def _run_tool(self, tool: Tool, args: dict, session: str) -> str:
        action = tool.confirm_action_for(args)
        invalid = tool.validate(args)
        if invalid is not None:
            self._audit(session, tool, action, args, "invalid", invalid.ok, invalid.message)
            return invalid.message
        if self._needs_confirmation(action):
            self._pending[session] = _Pending(tool, args, action,
                                              time.monotonic() + self.confirm_timeout)
            self._audit(session, tool, action, args, "awaiting_confirmation")
            return f"Should I {tool.describe(args)}? Say yes or no."
        return self._execute(tool, args, action, session)

    def _execute(self, tool: Tool, args: dict, action: str | None, session: str) -> str:
        log.info("tool", extra={"session": session, "tool": tool.name})
        try:
            result = tool.run(args)
        except Exception as exc:  # noqa: BLE001 - a failing tool must not kill the turn
            log.exception("tool %s failed", tool.name)
            self._audit(session, tool, action, args, "error", False, str(exc))
            return f"Sorry, that failed: {exc}"
        self._audit(session, tool, action, args, "ran", result.ok, result.message)
        return result.message

    def _resolve_pending(self, pending: _Pending, user_text: str, session: str) -> str | None:
        """Reply for a yes/no answer to a parked action, or None if the user
        moved on (the action is dropped and the turn is handled normally)."""
        answer = _yes_no(user_text)
        tool, args, action = pending.tool, pending.args, pending.action
        if answer is None:
            self._audit(session, tool, action, args, "expired", message="superseded")
            return None
        if time.monotonic() > pending.expires:
            self._audit(session, tool, action, args, "expired", message="timed out")
            return "That request timed out, so I didn't do it. Ask me again if you still want it."
        if answer == "no":
            self._audit(session, tool, action, args, "cancelled")
            return "Okay, cancelled."
        # Re-check: things may have changed while we waited for the answer.
        invalid = tool.validate(args)
        if invalid is not None:
            self._audit(session, tool, action, args, "invalid", invalid.ok, invalid.message)
            return invalid.message
        return self._execute(tool, args, action, session)

    def handle(self, user_text: str, session: str, extra_system: str | None = None) -> str:
        """Non-streaming convenience used by the HTTP service and voice loop."""
        return "".join(self.handle_stream(user_text, session, extra_system=extra_system)).strip()
