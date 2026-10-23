"""Leo's orchestrator.

For each turn it: (1) tries the tool registry — if a tool claims the text, runs
it (through the permission gate) and returns its result; otherwise (2) falls
back to the model as a normal chat turn, assembling context from memory.

This is the one place routing lives, so Phase 2 can add real intent
classification and agent dispatch here without touching clients or models.
"""

from __future__ import annotations

from typing import Iterator

from ..logging_setup import get_logger
from ..memory import MemoryStore
from ..models.base import Message, ModelBackend

log = get_logger("leo.orchestrator")


def _stream_words(text: str) -> Iterator[str]:
    """Yield text in word-sized chunks so tool output streams like model output."""
    for word in text.split(" "):
        yield word + " "


class Orchestrator:
    def __init__(self, config, backend: ModelBackend, memory: MemoryStore,
                 registry=None, permissions=None, ltm=None):
        self.config = config
        self.backend = backend
        self.memory = memory
        self.registry = registry
        self.permissions = permissions
        self.ltm = ltm
        self.persona = config.get("app", "persona", default="You are Leo, a helpful assistant.")
        self.context_turns = int(config.get("memory", "context_turns", default=12))
        self.ltm_k = int(config.get("memory", "ltm", "top_k", default=4))
        self.ltm_min = float(config.get("memory", "ltm", "min_score", default=0.15))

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
        # 1) Tool dispatch.
        if self.registry is not None:
            hit = self.registry.dispatch(user_text)
            if hit is not None:
                tool, args = hit
                self.memory.add(session, "user", user_text)
                if (tool.confirm_action and self.permissions is not None
                        and self.permissions.requires_confirmation(tool.confirm_action)):
                    msg = (f"That action ({tool.confirm_action}) needs confirmation. "
                           "The confirmation flow arrives in Phase 2.")
                else:
                    log.info("tool", extra={"session": session, "tool": tool.name})
                    msg = tool.run(args).message
                self.memory.add(session, "assistant", msg)
                yield from _stream_words(msg)
                return

        # 2) Chat via the model. Build context from history BEFORE persisting the
        #    current user turn, so the user message is not duplicated.
        log.info("turn", extra={"session": session, "intent": "chat"})
        system_text = self.persona
        facts = self._recall(user_text)
        if facts:
            system_text += "\n\nRelevant things you remember about the user:\n" + \
                "\n".join(f"- {f}" for f in facts)
        if extra_system:
            system_text += "\n\n" + extra_system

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

    def handle(self, user_text: str, session: str, extra_system: str | None = None) -> str:
        """Non-streaming convenience used by the HTTP service and voice loop."""
        return "".join(self.handle_stream(user_text, session, extra_system=extra_system)).strip()
