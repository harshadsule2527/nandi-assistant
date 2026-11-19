"""Notification delivery: how Leo tells you something when you didn't ask.

Used for reminders coming due and background jobs finishing. Each notification
goes to every channel that is available:

* the console (always), with a beep;
* a Windows toast, if ``winotify`` is installed (``pip install -e ".[reminders]"``),
  so it is seen when Leo's window is not in front;
* speech, when a voice loop is running. The voice entry points register their
  speaker with ``set_speaker``; ``deliver`` falls back to it when no ``tts`` is
  passed, so tools that only know ``deliver`` are spoken too.
"""

from __future__ import annotations

import sys
import threading
from typing import Callable

from ..logging_setup import get_logger

log = get_logger("leo.scheduler.notify")

_speaker: Callable[[str], object] | None = None
_speaker_lock = threading.Lock()


def set_speaker(speak: Callable[[str], object] | None) -> None:
    """Register (or clear, with None) the function that speaks notifications aloud."""
    global _speaker
    with _speaker_lock:
        _speaker = speak


def _beep() -> None:
    try:
        import winsound
        winsound.MessageBeep()
    except Exception:  # noqa: BLE001 - non-Windows or no sound device
        try:
            sys.stdout.write("\a")
            sys.stdout.flush()
        except Exception:  # noqa: BLE001
            pass


def _toast(title: str, text: str) -> bool:
    try:
        from winotify import Notification
    except ImportError:  # optional, Windows only
        return False
    try:
        Notification(app_id="Leo", title=title, msg=text[:250]).show()
        return True
    except Exception as exc:  # noqa: BLE001 - a failed toast must not block the other channels
        log.debug("toast failed: %s", exc)
        return False


def deliver(title: str, text: str, tts=None, spoken: str | None = None) -> None:
    """Deliver one notification across all available channels.

    ``spoken`` is what to say aloud when it should differ from the written
    text (a job summary with branch names and paths reads badly as speech).
    """
    print(f"\n\U0001f514  {title}: {text}\n", flush=True)
    _beep()
    _toast(title, text)
    with _speaker_lock:
        speak = tts.speak if tts is not None else _speaker
    if speak is None:
        return
    try:
        speak(spoken or f"{title}: {text}")
    except Exception as exc:  # noqa: BLE001
        log.warning("spoken notification failed: %s", exc)
