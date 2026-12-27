"""Pipecat pieces for waking Nandi on your voice (see ``speaker.py`` for the voice check).

* The speech-to-text service (``stt_pipecat.OwnerCheck``) scores each stretch of speech
  against your voice profile, in a thread alongside the transcription (so it adds no
  delay), and marks its transcription ``user_id = "owner"`` when it is you.
* ``VoiceWakeStrategy`` is Pipecat's wake-phrase gate that also opens for anything you
  say (a marked transcription), in any words: "are you there", "listen", "suno". Anyone
  can still wake Nandi with a wake phrase. Saying a sleep phrase ("go to sleep") pauses
  waking on your voice until the next wake phrase, for when you're talking to someone
  else or on a call.

Who Nandi listens to once awake (with a voice profile and ``[voice] voice_follow_ups =
"yours"``, whether or not your voice alone wakes it):

* **Any wake phrase** (``[voice] guests_can_wake = false``, the default): only you. Your own
  "Hey Nandi" is too short to be sure it's you (measured 2026-12-17: 29 of 36 takes scored
  under 0.68), so treating it as a guest's would open the gate to everyone.
* **You** (your voice, with or without a wake phrase): only you, until it sleeps. Other
  voices (the TV, a video, other people)
  are dropped before they reach Nandi: they get no reply, can't answer a "Should I ...?",
  can't interrupt Nandi, and don't keep it awake. The wake window closes
  ``wake_timeout_secs`` after the last thing *you* said or Nandi said, however loud the
  room is. One stretch of the TV that happens to sound like you then costs at most one
  reply, where it used to keep Nandi talking to the TV until the TV stopped.
* **Someone else**, with ``guests_can_wake = true``: a wake phrase in a voice that isn't
  yours lets anyone talk, as Pipecat's own gate does.

Importing this module needs pipecat (the Python 3.12 venv).
"""

from __future__ import annotations

from pipecat.frames.frames import (
    BotSpeakingFrame,
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InterimTranscriptionFrame,
    TranscriptionFrame,
    UserSpeakingFrame,
    VADUserStartedSpeakingFrame,
)
from pipecat.turns.types import ProcessFrameResult
from pipecat.turns.user_start.wake_phrase_user_turn_start_strategy import (
    WakePhraseUserTurnStartStrategy,
    _WakeState,
)

from ..logging_setup import get_logger
from .diagnostics import emit_voice_outcome, frame_detail
from .speaker import OWNER

log = get_logger("nandi.voice.wake")

VOICE = "your voice"   # the "phrase" reported when your voice woke Nandi


def _report_outcome(kind: str, frame) -> None:
    """Record why this stretch of speech did or didn't wake Nandi. Never breaks a turn."""
    try:
        emit_voice_outcome(kind, frame_detail(frame))
    except Exception:  # noqa: BLE001
        log.debug("could not report the voice outcome", exc_info=True)


class VoiceWakeStrategy(WakePhraseUserTurnStartStrategy):
    """``voice``: your voice alone, in any words, wakes Nandi.
    ``verify``: your voice can be checked (you have enrolled); defaults to ``voice``.
    ``owner_follow_ups``: once you woke Nandi, only your voice is answered until it sleeps.
    ``guests_can_wake``: a wake phrase in a voice that isn't yours lets anyone talk; when
    False every wake phrase counts as yours."""

    def __init__(self, *, phrases: list[str], timeout: float, voice: bool = True,
                 verify: bool | None = None, owner_follow_ups: bool = True,
                 guests_can_wake: bool = False, protect_first_command: bool = False, **kwargs):
        super().__init__(phrases=phrases, timeout=timeout, **kwargs)
        self._verify = voice if verify is None else verify
        self._voice = voice and self._verify
        self._voice_paused = False
        self._guests_can_wake = guests_can_wake
        self._protect_first_command = protect_first_command
        self._owner_follow_ups = self._verify and owner_follow_ups
        self._owner_session = False      # awake because you woke it (not a guest)
        self._waker_is_owner = False     # the transcription being checked for a wake phrase

    @property
    def listening_for_voice(self) -> bool:
        """True while asleep and your voice alone would wake Nandi."""
        return self._voice and not self._voice_paused and self.state == _WakeState.IDLE

    @property
    def awake(self) -> bool:
        return self.state == _WakeState.AWAKE

    def addressed(self, mine: bool) -> bool:
        """Whether speech arriving now counts as said to Nandi: it's awake, or this is your
        voice and your voice alone wakes it. (Which turns are kept for review.)"""
        return self.awake or (mine and self.listening_for_voice)

    @property
    def voice_paused(self) -> bool:
        return self._voice_paused

    @property
    def only_owner(self) -> bool:
        """True while awake for you: speech that isn't your voice is to be dropped."""
        return self._owner_follow_ups and self._owner_session and self.state == _WakeState.AWAKE

    @property
    def needs_voice_check(self) -> bool:
        """Whether the next stretch of speech should be scored against your voice: while
        asleep (to wake on your voice, and to tell whether a wake phrase was said by you)
        and while awake for you. Not while a guest has Nandi awake: anyone may talk then."""
        if not self._verify:
            return False
        return self.state == _WakeState.IDLE or self.only_owner

    def sleep(self) -> None:
        """Go back to sleep now; until the next wake phrase, your voice alone won't wake
        Nandi."""
        self._voice_paused = True
        if self.state == _WakeState.AWAKE:
            self._transition_to_idle()

    async def _process_idle(self, frame: Frame) -> ProcessFrameResult:
        if isinstance(frame, (BotStartedSpeakingFrame, BotStoppedSpeakingFrame)):
            # Let downstream strategies (BargeInStartStrategy) track bot speech even when
            # the wake window closes mid-reply, so _bot_speaking never gets stuck True.
            return ProcessFrameResult.CONTINUE
        if isinstance(frame, TranscriptionFrame):
            mine = frame.user_id == OWNER
            if self.listening_for_voice and mine and frame.text.strip():
                self._transition_to_awake(VOICE)
                _report_outcome("woke", frame)
                await self.trigger_user_turn_started()
                return ProcessFrameResult.STOP
            self._waker_is_owner = mine   # read if this frame completes a wake phrase
            if (self._protect_first_command and self._owner_follow_ups
                    and not self._guests_can_wake and not mine):
                # Short wake words are hard to verify. Allow a bare greeting, but
                # never pass an unverified command in the same audio segment.
                from ..voice_pipecat import strip_wake_phrase
                if strip_wake_phrase(frame.text, self._phrases):
                    self._accumulated_text = ""
                    await self.trigger_reset_aggregation()
                    _report_outcome("speaker_below_threshold", frame)
                    return ProcessFrameResult.STOP
            listening = self.listening_for_voice
            result = await super()._process_idle(frame)
            if self.state == _WakeState.AWAKE:
                _report_outcome("woke", frame)
            elif frame.text.strip():
                # Your voice alone would wake Nandi, and this wasn't scored as yours: the score
                # (when there was one) is the cause. Otherwise no wake phrase was said.
                scored = "score" in frame_detail(frame)
                _report_outcome("speaker_below_threshold" if listening and not mine and scored
                                else "no_wake_phrase", frame)
            return result
        return await super()._process_idle(frame)

    async def _process_awake(self, frame: Frame) -> ProcessFrameResult:
        if not self.only_owner:
            return await super()._process_awake(frame)
        # Awake for you. The speech-to-text service has already dropped final
        # transcriptions in other voices, so one arriving here is yours: it keeps Nandi
        # awake and goes on to start your turn. Raw voice activity and partial words
        # aren't checked yet (they may be the TV), so they neither keep Nandi awake nor
        # start a turn; a turn started on them would cut off Nandi's reply while it thinks.
        if isinstance(frame, TranscriptionFrame):
            if frame.user_id != OWNER:   # defensive: an unchecked one got through
                log.info("ignored speech that isn't your voice",
                         extra={"heard": frame.text.strip()[:80]})
                await self.trigger_reset_aggregation()
                return ProcessFrameResult.STOP
            self._refresh_timeout()
            return ProcessFrameResult.CONTINUE
        if isinstance(frame, (VADUserStartedSpeakingFrame, UserSpeakingFrame,
                              InterimTranscriptionFrame)):
            return ProcessFrameResult.STOP
        if isinstance(frame, BotSpeakingFrame):
            self._refresh_timeout()      # don't fall asleep in the middle of a reply
        return ProcessFrameResult.CONTINUE

    async def handle_user_turn_started(self):
        # Pipecat refreshes the window whenever a turn starts. Awake for you, a turn only
        # starts on your words, which refreshed it already.
        if not self.only_owner:
            await super().handle_user_turn_started()

    def _transition_to_awake(self, phrase: str):
        if phrase != VOICE:
            self._voice_paused = False   # a wake phrase turns waking on your voice back on
        self._owner_session = phrase == VOICE or (
            self._verify and (self._waker_is_owner or not self._guests_can_wake))
        self._waker_is_owner = False
        mine_only = self._owner_follow_ups and self._owner_session
        log.info("awake", extra={"listening to": "you only" if mine_only else "anyone"})
        super()._transition_to_awake(phrase)

    def _transition_to_idle(self):
        self._owner_session = False
        super()._transition_to_idle()
