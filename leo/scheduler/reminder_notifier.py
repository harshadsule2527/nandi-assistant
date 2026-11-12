"""Polling notifier that fires reminders at their due time.

Lightweight by design: a daemon thread polls the reminder store every few
seconds, delivers any that are due, and marks them fired so they don't repeat.
This is the seed of the Phase 3 scheduler; the same pattern will later drive
self-healing health checks.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from ..logging_setup import get_logger
from .notify import deliver

log = get_logger("leo.scheduler.reminder")


class ReminderNotifier:
    def __init__(self, store, poll_seconds: int = 15, tts=None,
                 sink: Callable[[str, str], None] | None = None):
        self.store = store
        self.poll = max(1, int(poll_seconds))
        self.tts = tts
        self.sink = sink or (lambda title, text: deliver(title, text, tts=self.tts))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> int:
        """Fire all currently-due reminders. Returns how many fired."""
        fired = 0
        for row in self.store.due_now(time.time()):
            # Claim it first, so two Leo processes never announce the same reminder.
            if not self.store.mark_fired(row["id"]):
                continue
            try:
                self.sink("Reminder", row["text"])
            except Exception:  # noqa: BLE001 - one bad delivery must not block the rest
                log.exception("reminder delivery failed")
            fired += 1
            log.info("reminder fired", extra={"id": row["id"]})
        return fired

    def _loop(self) -> None:
        while not self._stop.wait(self.poll):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - never let the loop die
                log.exception("reminder notifier tick failed")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="leo-reminder-notifier",
                                        daemon=True)
        self._thread.start()
        log.info("reminder notifier started", extra={"poll_seconds": self.poll})

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def run_forever(self) -> None:
        """Foreground run for a standalone notifier process."""
        self.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
