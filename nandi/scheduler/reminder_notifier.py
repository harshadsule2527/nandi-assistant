"""Polling notifier that fires reminders at their due time.

Lightweight by design: a daemon thread polls the reminder store every few
seconds, delivers any that are due, and marks them fired so they don't repeat.

The loop sends a heartbeat each round, so the watchdog can tell a hung loop
from a healthy one (``alive``) and replace it (``restart``).
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from ..logging_setup import get_logger
from .notify import deliver

log = get_logger("nandi.scheduler.reminder")


class ReminderNotifier:
    def __init__(self, store, poll_seconds: int = 15, tts=None,
                 sink: Callable[[str, str], None] | None = None, *, owns_store: bool = False):
        self.store = store
        self._owns_store = owns_store
        self.poll = max(1, int(poll_seconds))
        self.tts = tts
        self.sink = sink or (lambda title, text: deliver(title, text, tts=self.tts))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_beat = 0.0  # monotonic time of the loop's last round

    def tick(self) -> int:
        """Fire all currently-due reminders. Returns how many fired."""
        fired = 0
        for row in self.store.due_now(time.time()):
            # Claim it first, so two Nandi processes never announce the same reminder.
            if not self.store.mark_fired(row["id"]):
                continue
            try:
                self.sink("Reminder", row["text"])
            except Exception:  # noqa: BLE001 - one bad delivery must not block the rest
                log.exception("reminder delivery failed")
            fired += 1
            log.info("reminder fired", extra={"id": row["id"]})
        return fired

    def _loop(self, stop: threading.Event) -> None:
        # ``stop`` is this thread's own event: after a restart, a hung old thread
        # that wakes up sees its event set and exits instead of running twice.
        self.last_beat = time.monotonic()
        while not stop.wait(self.poll):
            self.last_beat = time.monotonic()
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - never let the loop die
                log.exception("reminder notifier tick failed")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._spawn()

    def _spawn(self) -> None:
        self._stop = threading.Event()
        self.last_beat = time.monotonic()
        self._thread = threading.Thread(target=self._loop, args=(self._stop,),
                                        name="nandi-reminder-notifier", daemon=True)
        self._thread.start()
        log.info("reminder notifier started", extra={"poll_seconds": self.poll})

    def alive(self, stale_after: float | None = None) -> bool:
        """True while the loop thread runs and its heartbeat is fresh.

        A round is one poll plus delivering what's due (a spoken reminder takes
        a few seconds), so the default allows three polls plus a minute.
        """
        if self._thread is None or not self._thread.is_alive():
            return False
        limit = stale_after if stale_after is not None else 3 * self.poll + 60
        return time.monotonic() - self.last_beat <= limit

    def restart(self) -> None:
        """Replace the loop thread, even if the old one is hung."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._spawn()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        if self._owns_store and hasattr(self.store, "close"):
            try:
                self.store.close()
            except Exception:  # noqa: BLE001
                log.debug("closing reminder store failed", exc_info=True)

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
