"""Console (simulated) voice engines.

No microphone, models, or audio output required: the wake word is an Enter
press, "listening" reads a typed line, and "speaking" prints. This lets the
full voice control-flow run and be tested anywhere, and is the automatic
fallback for any real engine that isn't ready yet.
"""

from __future__ import annotations

import threading

from .base import Listener, TextToSpeech, WakeWord


class ConsoleWakeWord(WakeWord):
    name = "console"

    def available(self) -> bool:
        return True

    def wait(self, stop: threading.Event | None = None) -> bool:
        if stop is not None and stop.is_set():
            return False
        try:
            input('\n[wake] press Enter to talk (type nothing + Enter), Ctrl+C to quit... ')
        except EOFError:
            return False
        return True


class ConsoleListener(Listener):
    name = "console"

    def available(self) -> bool:
        return True

    def listen(self) -> str:
        try:
            return input("you (type what you'd say)> ").lstrip("﻿").strip()
        except EOFError:
            return ""


class ConsoleTTS(TextToSpeech):
    name = "console"

    def available(self) -> bool:
        return True

    def speak(self, text: str, stop: threading.Event | None = None) -> None:
        print(f"nandi (speaks)> {text}")
