"""When your speech starts a turn, and when it may interrupt Nandi (Pipecat).

Pipecat's default starts your turn the moment voice detection hears sound, and a turn
that starts while Nandi is talking interrupts it. On speakers that means a cough, an "mm",
the TV or a bit of Nandi's own voice leaking past echo cancellation cuts Nandi off.

``BargeInStartStrategy`` keeps the instant start while Nandi is quiet, and while Nandi is
talking waits for words: at least ``min_words`` of them, or one of the short
``phrases`` ("stop", "wait", "ruko") on its own. Anything less is dropped, so it doesn't
end up glued to the front of your next request. With Whisper the words arrive once you
pause, so an interruption lands then, not on the first syllable.

Importing this module needs pipecat (the Python 3.12 venv).
"""

from __future__ import annotations

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    VADUserStartedSpeakingFrame,
)
from pipecat.turns.types import ProcessFrameResult
from pipecat.turns.user_start.base_user_turn_start_strategy import BaseUserTurnStartStrategy

from ..logging_setup import get_logger
from .transcript_filter import is_barge_in, normalize

log = get_logger("nandi.voice.barge_in")


class BargeInStartStrategy(BaseUserTurnStartStrategy):
    def __init__(self, *, min_words: int = 2, phrases: list[str] | None = None, **kwargs):
        super().__init__(**kwargs)
        self._min_words = max(1, int(min_words))
        self._phrases = frozenset(normalize(p) for p in phrases or [] if normalize(p))
        self._bot_speaking = False

    @property
    def bot_speaking(self) -> bool:
        return self._bot_speaking

    async def handle_user_turn_started(self):
        # Nandi stops when your turn starts; the next turn starts from "Nandi is quiet".
        self._bot_speaking = False

    async def process_frame(self, frame: Frame) -> ProcessFrameResult:
        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            if not self._bot_speaking:
                await self.trigger_user_turn_started()
                return ProcessFrameResult.STOP
        elif isinstance(frame, (TranscriptionFrame, InterimTranscriptionFrame)):
            return await self._transcript(frame)
        return ProcessFrameResult.CONTINUE

    async def _transcript(self, frame) -> ProcessFrameResult:
        text = frame.text.strip()
        if not text:
            return ProcessFrameResult.CONTINUE
        if self._bot_speaking and not is_barge_in(text, self._min_words, self._phrases):
            if isinstance(frame, TranscriptionFrame):
                log.info("not an interruption", extra={"heard": text[:80]})
                await self.trigger_reset_aggregation()
            return ProcessFrameResult.CONTINUE
        # Nandi is quiet (voice detection missed soft speech), or a real interruption.
        await self.trigger_user_turn_started()
        return ProcessFrameResult.STOP
