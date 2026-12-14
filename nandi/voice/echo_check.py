"""``nandi echo-check``: does Nandi hear itself on these speakers?

Runs the real Pipecat voice pipeline, has Nandi say a few sentences through the speakers
(the same path as its replies), and counts what Whisper transcribes meanwhile. The wake
phrase is swapped for one nobody says, so no turn starts and no reply fires, but voice
detection and Whisper still run on every bit of speech the mic delivers. In a quiet
room, every transcript is Nandi hearing its own voice: 0 is the goal.

``--no-aec`` runs the same check with echo cancellation and the mic mute both off, to
confirm the mic does hear the speakers (otherwise a 0 means nothing: muted speakers,
or headphones).
"""

from __future__ import annotations

import asyncio
import threading
import time

SENTENCES = [
    "Here's what I found. The weather tomorrow looks mostly sunny, with a light breeze in the "
    "afternoon and a cool evening, so a jacket might be a good idea.",
    "What would you like to do? I can open an app, find a file, set a reminder, or write "
    "something down for you.",
    "It seems there's no app with that name on this computer. Could you tell me the full name "
    "of the app you want to open?",
    "Sure, let's look at some recent news. Do you want a specific source, or should I give you "
    "a short summary of the main headlines?",
]
_NOBODY_SAYS = "zebra pineapple quartz"


def run_echo_check(config, no_aec: bool = False) -> int:
    from pipecat.frames.frames import TranscriptionFrame
    from pipecat.services.whisper.stt import WhisperSTTService

    from .. import voice_pipecat as vp

    voice = config.data.setdefault("voice", {})
    voice["wake_phrases"] = [_NOBODY_SAYS]
    voice["pipecat_log_level"] = "ERROR"
    voice["voice_wake"] = "off"             # count every transcript, whoever it sounds like
    if no_aec:
        voice["echo_cancellation"] = "off"
        voice["half_duplex"] = False

    heard: list[str] = []
    original = WhisperSTTService.run_stt

    async def run_stt(self, audio):
        async for frame in original(self, audio):
            if isinstance(frame, TranscriptionFrame) and frame.text.strip():
                heard.append(frame.text.strip())
                print(f"   mic heard: {frame.text.strip()!r}", flush=True)
            yield frame

    announcer = vp.VoiceAnnouncer()
    done = threading.Event()

    def speak_all():
        while announcer._worker is None and not done.is_set():
            time.sleep(0.2)
        time.sleep(5)                       # models finish loading; a moment of room noise
        for sentence in SENTENCES:
            print(f"Nandi says: {sentence}", flush=True)
            announcer.speak(sentence)
            time.sleep(len(sentence) / 14 + 3)   # ~14 characters a second, then a pause
        time.sleep(2)
        done.set()

    async def main():
        task = asyncio.create_task(vp._run(config, announcer))
        while not done.is_set():
            if task.done():                 # the pipeline failed to start
                done.set()
                await task
            await asyncio.sleep(0.5)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    print("Keep the room quiet for about a minute; Nandi will talk through the speakers.\n")
    WhisperSTTService.run_stt = run_stt
    try:
        threading.Thread(target=speak_all, daemon=True).start()
        asyncio.run(main())
    finally:
        WhisperSTTService.run_stt = original

    mode = "echo cancellation and mic mute OFF" if no_aec else "normal settings"
    print(f"\n[{mode}] Nandi said {len(SENTENCES)} sentences; the mic picked up its voice "
          f"{len(heard)} time(s).")
    if no_aec:
        if not heard:
            print("The mic never heard the speakers: they're muted, too quiet, or this is "
                  "headphones. The normal check can't show anything until it does.")
        else:
            print("Good: the mic hears the speakers, so the normal check is meaningful.")
        return 0
    if heard:
        print("Nandi heard itself. Try a lower speaker volume, and tell Claude what it heard.")
        return 1
    print("Nandi didn't hear itself. (Run with --no-aec once to be sure the mic can hear the "
          "speakers at all.)")
    return 0
