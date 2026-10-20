"""Abstract voice engine interfaces.

Kept dependency-free (standard library only) so the package imports anywhere.
Concrete engines import numpy / sounddevice / ML libs lazily inside methods.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod


class VoiceError(RuntimeError):
    """Raised when a voice engine cannot operate (missing dep/model/device)."""


class WakeWord(ABC):
    """Detects the wake phrase and blocks until it is heard."""

    name: str = "base"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def wait(self, stop: threading.Event | None = None) -> bool:
        """Block until the wake word is detected.

        Returns True when detected, False if ``stop`` was set first.
        """


class Listener(ABC):
    """Captures one spoken utterance and returns its transcription."""

    name: str = "base"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def listen(self) -> str:
        """Record until the speaker pauses, return transcribed text (may be empty)."""


class TextToSpeech(ABC):
    """Speaks text aloud."""

    name: str = "base"

    @abstractmethod
    def available(self) -> bool: ...

    @abstractmethod
    def speak(self, text: str, stop: threading.Event | None = None) -> None:
        """Synthesize and play ``text``. If ``stop`` is set mid-speech, cut off."""
