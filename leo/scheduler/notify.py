"""Notification delivery sinks.

Standard-library by default: prints to the console and beeps (winsound on
Windows, terminal bell elsewhere). A Windows toast is shown if 'winotify' is
installed (optional). If a TTS engine is passed, the reminder is also spoken.
"""

from __future__ import annotations

import sys

from ..logging_setup import get_logger

log = get_logger("leo.scheduler.notify")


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
        Notification(app_id="Leo", title=title, msg=text).show()
        return True
    except Exception:  # noqa: BLE001 - winotify optional / not Windows
        return False


def deliver(title: str, text: str, tts=None) -> None:
    """Deliver one notification across all available channels."""
    print(f"\n\U0001f514  {title}: {text}\n", flush=True)
    _beep()
    _toast(title, text)
    if tts is not None:
        try:
            tts.speak(f"{title}: {text}")
        except Exception as exc:  # noqa: BLE001
            log.debug("TTS notification failed: %s", exc)
