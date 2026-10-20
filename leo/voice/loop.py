"""The voice loop: wake -> listen -> orchestrate -> speak, repeat.

Engine-agnostic: it drives whatever WakeWord / Listener / TextToSpeech it is
given (real or console). Speaks the reply sentence-by-sentence so playback
starts sooner and can be interrupted between sentences.
"""

from __future__ import annotations

import re
import threading

from ..logging_setup import get_logger
from .base import Listener, TextToSpeech, WakeWord

log = get_logger("leo.voice.loop")

_STOP_PHRASES = {"stop", "goodbye", "good bye", "exit", "quit", "shut down", "shutdown", "that's all"}
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]?")


class VoiceLoop:
    def __init__(self, wake: WakeWord, listener: Listener, tts: TextToSpeech,
                 orchestrator, session: str, wake_label: str = "the wake word"):
        self.wake = wake
        self.listener = listener
        self.tts = tts
        self.orchestrator = orchestrator
        self.session = session
        self.wake_label = wake_label
        self._stop = threading.Event()

    def _speak(self, text: str) -> None:
        for sentence in _SENTENCE_RE.findall(text):
            s = sentence.strip()
            if s:
                self.tts.speak(s, stop=self._stop)

    def run_once(self) -> bool:
        """One wake/interaction cycle. Returns False to end the loop."""
        if not self.wake.wait(self._stop):
            return False
        print("[listening...]")
        text = self.listener.listen()
        if not text:
            print("[heard nothing]")
            return True
        print(f"[you] {text}")

        if text.lower().strip(" .!?") in _STOP_PHRASES:
            self.tts.speak("Goodbye.")
            return False

        try:
            reply = self.orchestrator.handle(text, self.session)
        except Exception as exc:  # noqa: BLE001
            log.exception("orchestrator failed during voice turn")
            self.tts.speak("Sorry, something went wrong.")
            print(f"[error] {exc}")
            return True

        print(f"[leo] {reply}")
        self._speak(reply)
        return True

    def run(self) -> None:
        print(f'Leo voice loop ready. Wake: "{self.wake_label}". Say "stop" to end.\n')
        print(f"[engines] wake={self.wake.name}  stt={self.listener.name}  tts={self.tts.name}")
        try:
            while self.run_once():
                pass
        except KeyboardInterrupt:
            print("\n[interrupted]")
        finally:
            self._stop.set()
        print("Leo voice loop stopped.")
