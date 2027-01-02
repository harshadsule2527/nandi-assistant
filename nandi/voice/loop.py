"""The voice loop: wake -> listen -> orchestrate -> speak, repeat.

Engine-agnostic: it drives whatever WakeWord / Listener / TextToSpeech it is
given (real or console). Speaks the reply sentence-by-sentence so playback
starts sooner and can be interrupted between sentences.
"""

from __future__ import annotations

import re
import threading

from ..logging_setup import get_logger
from ..orchestrator.orchestrator import VoiceTurn
from ..tools.documents import document_candidate
from ..tools.work_context import work_candidate
from ..tools.desktop_workspace import desktop_candidate
from ..tools.file_organizer import organizer_candidate
from ..tools.personal_memory import personal_candidate
from ..tools.task_plan import plan_candidate
from .base import Listener, TextToSpeech, WakeWord
from .speech_text import to_speech

log = get_logger("nandi.voice.loop")

_STOP_PHRASES = {"stop", "goodbye", "good bye", "exit", "quit", "shut down", "shutdown", "that's all"}
# Matches one leading sentence up to and including its terminator (. ! ?).
_SENTENCE_PIECE = re.compile(r"\s*[^.!?]*[.!?]")

# Appended to the system prompt for voice turns so replies are plain and short.
VOICE_STYLE = (
    "Your reply will be spoken aloud by text-to-speech. Reply in short, natural "
    "spoken sentences. Do not use markdown, asterisks, bullet points, numbered "
    "lists, headings, code blocks, or emoji. Keep it brief and conversational."
)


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

    def _speak_complete_sentences(self, buffer: str) -> str:
        """Speak each complete sentence in ``buffer``; return the unfinished remainder.

        Speaking as sentences arrive means playback starts after the first
        sentence is generated, not after the whole reply — big latency win.
        """
        while True:
            m = _SENTENCE_PIECE.match(buffer)
            if not m:
                return buffer
            sentence = m.group().strip()
            buffer = buffer[m.end():]
            if sentence:
                self.tts.speak(to_speech(sentence), stop=self._stop)

    def run_once(self) -> bool:
        """One wake/interaction cycle. Returns False to end the loop."""
        if not self.wake.wait(self._stop):
            return False
        print("[listening...]")
        text = self.listener.listen()
        if not text:
            print("[heard nothing]")
            return True
        pending = getattr(self.orchestrator, "pending_personal_change", None)
        private = (personal_candidate(text) or plan_candidate(text) or document_candidate(text) or work_candidate(text)
                   or desktop_candidate(text) or organizer_candidate(text) or (pending and pending(self.session)))
        print(f"[you] {'[private]' if private else text}")

        if text.lower().strip(" .!?") in _STOP_PHRASES:
            self.tts.speak("Goodbye.")
            return False

        print("[nandi] ", end="", flush=True)
        buffer = ""
        turn = VoiceTurn()
        try:
            for chunk in turn.stream(lambda: self.orchestrator.handle_stream(
                    text, self.session, extra_system=VOICE_STYLE)):
                if not turn.private_reply:
                    print(chunk, end="", flush=True)
                buffer += chunk
                buffer = self._speak_complete_sentences(buffer)
            if turn.private_reply:
                print("[private]", end="", flush=True)
            tail = buffer.strip()
            if tail:
                self.tts.speak(to_speech(tail), stop=self._stop)
        except Exception as exc:  # noqa: BLE001
            if private or turn.private_reply:
                log.error("orchestrator failed during private voice turn")
            else:
                log.exception("orchestrator failed during voice turn")
                print(f"\n[error] {exc}")
            self.tts.speak("Sorry, something went wrong.")
        print()
        return True

    def _warmup(self) -> None:
        """Preload models so the first interaction isn't slowed by cold loads."""
        print("[warming up models... this takes a moment on first run]")
        if hasattr(self.orchestrator, "start_warmup"):
            self.orchestrator.start_warmup(extra_system=VOICE_STYLE)
        try:
            if hasattr(self.listener, "warmup"):
                self.listener.warmup()
        except Exception as exc:  # noqa: BLE001
            log.debug("listener warmup failed: %s", exc)

    def run(self) -> None:
        print(f'Nandi voice loop ready. Wake: "{self.wake_label}". Say "stop" to end.\n')
        print(f"[engines] wake={self.wake.name}  stt={self.listener.name}  tts={self.tts.name}")
        self._warmup()
        try:
            while self.run_once():
                pass
        except KeyboardInterrupt:
            print("\n[interrupted]")
        finally:
            self._stop.set()
        print("Nandi voice loop stopped.")
