"""Pipecat pieces for waking Leo on your voice (see ``speaker.py`` for the voice check).

* The speech-to-text service (``stt_pipecat.OwnerCheck``) scores each stretch of speech
  against your voice profile while Leo is asleep, and marks its transcription
  ``user_id = "owner"`` when it is you. The check runs in a thread alongside the
  transcription, so it adds no delay.
* ``VoiceWakeStrategy`` is Pipecat's wake-phrase gate that also opens for anything you
  say (a marked transcription), in any words: "are you there", "listen", "suno". Anyone
  can still wake Leo with a wake phrase. Saying a sleep phrase ("go to sleep") pauses
  waking on your voice until the next wake phrase, for when you're talking to someone
  else or on a call.

Importing this module needs pipecat (the Python 3.12 venv).
"""

from __future__ import annotations

from pipecat.frames.frames import Frame, TranscriptionFrame
from pipecat.turns.types import ProcessFrameResult
from pipecat.turns.user_start.wake_phrase_user_turn_start_strategy import (
    WakePhraseUserTurnStartStrategy,
    _WakeState,
)

from ..logging_setup import get_logger
from .speaker import OWNER

log = get_logger("leo.voice.wake")

VOICE = "your voice"   # the "phrase" reported when your voice woke Leo


class VoiceWakeStrategy(WakePhraseUserTurnStartStrategy):
    def __init__(self, *, phrases: list[str], timeout: float, voice: bool = True, **kwargs):
        super().__init__(phrases=phrases, timeout=timeout, **kwargs)
        self._voice = voice
        self._voice_paused = False

    @property
    def listening_for_voice(self) -> bool:
        """True while asleep and your voice alone would wake Leo."""
        return self._voice and not self._voice_paused and self.state == _WakeState.IDLE

    @property
    def voice_paused(self) -> bool:
        return self._voice_paused

    def sleep(self) -> None:
        """Go back to sleep now; until the next wake phrase, your voice alone won't wake
        Leo."""
        self._voice_paused = True
        if self.state == _WakeState.AWAKE:
            self._transition_to_idle()

    async def _process_idle(self, frame: Frame) -> ProcessFrameResult:
        if (self.listening_for_voice and isinstance(frame, TranscriptionFrame)
                and frame.user_id == OWNER and frame.text.strip()):
            self._transition_to_awake(VOICE)
            await self.trigger_user_turn_started()
            return ProcessFrameResult.STOP
        return await super()._process_idle(frame)

    def _transition_to_awake(self, phrase: str):
        if phrase != VOICE:
            self._voice_paused = False   # a wake phrase turns waking on your voice back on
        super()._transition_to_awake(phrase)
