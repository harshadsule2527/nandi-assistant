"""Offline mock backend.

Lets the whole pipeline (client -> orchestrator -> memory) run and be tested
before Ollama is installed. It streams a short canned reply word-by-word so
streaming behaviour is exercised end to end.
"""

from __future__ import annotations

from typing import Iterator

from .base import Message, ModelBackend


class MockBackend(ModelBackend):
    name = "mock"

    def available(self) -> bool:
        return True

    def generate(self, messages: list[Message], **opts) -> Iterator[str]:
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        reply = (
            f"[mock] I heard: \"{last_user.strip()}\". "
            "I'm Nandi running on the offline mock backend. "
            "Install Ollama and pull a model to get real answers."
        )
        for word in reply.split(" "):
            yield word + " "
