"""Mic recovery: when a headset is unplugged, a Bluetooth headset drops or connects, or the
PC wakes from sleep, Nandi reopens its mic and speakers instead of going deaf.

Two signals, either one enough:

* Windows' own device events (Core Audio, through pycaw): a device added, removed, enabled
  or disabled, or the default mic or speakers changed (Windows switches the default when you
  plug in or connect a headset). A burst of events within a second counts once.
* The mic going quiet: no sound blocks for ``[voice] mic_stall_secs`` (3), or a stream that
  stopped on its own. A working mic sends a block every 20 ms even in a silent room, so
  silence means the device is gone or hung (after sleep, say).

Recovery closes both streams, has PortAudio list the devices again and opens the Windows
defaults (or the configured devices, while they exist). With no mic at all it keeps trying
every few seconds until one appears. You're told what it's listening on now: on the console,
in the log, and in a notification (at most one a minute).

Used by the echo-cancelling transport (``aec_transport``), the voice default. The fallback
without echo cancellation (Pipecat's PyAudio transport) isn't covered.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Callable

from ..logging_setup import get_logger
from ..observability import emit_event

log = get_logger("nandi.voice.recovery")

DEBOUNCE_SECS = 1.0     # Windows sends several events for one plug or unplug
RETRY_SECS = (2, 3, 5, 10)
NOTIFY_EVERY_SECS = 60


class DeviceWatcher:
    """Windows audio device events (Core Audio notifications, through pycaw), each one
    reported by calling ``on_change(reason)`` on a COM thread."""

    def __init__(self, on_change: Callable[[str], None]):
        self.on_change = on_change
        self._enumerator = None
        self._client = None

    def start(self) -> bool:
        """Register for events (on the calling thread); False when not available."""
        if sys.platform != "win32":
            return False
        try:
            from pycaw.callbacks import MMNotificationClient
            from pycaw.utils import AudioUtilities
        except ImportError:
            log.info("no audio device events (pycaw missing): watching the mic stream only")
            return False
        report = self.on_change

        class _Client(MMNotificationClient):
            def on_default_device_changed(self, flow, flow_id, role, role_id, default_device_id):
                if role == "eConsole" and flow in ("eRender", "eCapture"):
                    report("the default " + ("mic" if flow == "eCapture" else "speakers")
                           + " changed")

            def on_device_added(self, added_device_id):
                report("an audio device was added")

            def on_device_removed(self, removed_device_id):
                report("an audio device was removed")

            def on_device_state_changed(self, device_id, new_state, new_state_id):
                report(f"an audio device is now {new_state.lower()}")

            def on_property_value_changed(self, *args):  # constant chatter: ignored
                return None

        try:
            self._enumerator = AudioUtilities.GetDeviceEnumerator()
            self._client = _Client()
            self._enumerator.RegisterEndpointNotificationCallback(self._client)
            return True
        except Exception:  # noqa: BLE001 - the stream watch still works without events
            log.exception("could not watch for audio device events")
            self._enumerator = self._client = None
            return False

    def close(self) -> None:
        if self._enumerator is not None and self._client is not None:
            try:
                self._enumerator.UnregisterEndpointNotificationCallback(self._client)
            except Exception:  # noqa: BLE001
                log.debug("unregistering audio device events failed", exc_info=True)
        self._enumerator = self._client = None


def _say(names: dict) -> str:
    mic = names.get("mic") or "the default mic"
    return f"Now listening on {mic}."


class MicRecovery:
    """Watches a ``DeviceAudio`` and reopens it when its devices change or the mic dies."""

    def __init__(self, device, *, stall_secs: float = 3.0, poll_secs: float = 0.5,
                 watcher_factory: Callable[[Callable[[str], None]], object] | None = DeviceWatcher,
                 notify: Callable[[str, str, str | None], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, com_init: bool = True):
        self.device = device
        self.stall_secs = float(stall_secs)
        self.poll_secs = float(poll_secs)
        self.watcher_factory = watcher_factory
        self.notify = notify
        self.clock = clock
        self.com_init = com_init
        self.recoveries = 0
        self._changed = threading.Event()
        self._reason = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failures = 0
        self._next_try = 0.0
        self._last_notice = float("-inf")
        self._names = {}

    # -- control ---------------------------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._names = self.device.device_names() if self.device.running else {}
        self._thread = threading.Thread(target=self._run, name="nandi-mic-recovery", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def device_changed(self, reason: str) -> None:
        """A device event (any thread)."""
        self._reason = reason
        self._changed.set()

    # -- the watch -------------------------------------------------------------------------
    def _run(self) -> None:
        watcher = None
        com_initialized = False
        if self.com_init and sys.platform == "win32":
            try:
                import comtypes
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
                com_initialized = True
            except Exception:  # noqa: BLE001 - already initialized: fine
                pass
        if self.watcher_factory is not None:
            watcher = self.watcher_factory(self.device_changed)
            try:
                watcher.start()
            except Exception:  # noqa: BLE001
                log.exception("audio device watcher failed to start")
        try:
            while not self._stop.wait(self.poll_secs):
                try:
                    self.check()
                except Exception:  # noqa: BLE001 - the watch must outlive one bad check
                    log.exception("mic recovery check failed")
        finally:
            if watcher is not None:
                watcher.close()
            if com_initialized:
                try:
                    import comtypes
                    comtypes.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass

    def problem(self) -> str | None:
        """Why the devices should be reopened now, or None."""
        if getattr(self.device, "reopening", False):
            return None          # someone is reopening it right now
        if self._changed.is_set():
            return self._reason or "the audio devices changed"
        if not self.device.running:
            return "no microphone was open"
        if not self.device.streams_active():
            return "an audio stream stopped"
        if self.clock() - self.device.last_mic > self.stall_secs:
            return "the microphone stopped sending sound"
        return None

    def check(self) -> bool:
        """One look; reopens if needed. True when it reopened the devices."""
        reason = self.problem()
        if reason is None:
            return False
        now = self.clock()
        device_event = self._changed.is_set()
        if not device_event and now < self._next_try:
            return False
        if not device_event:
            # Not a plug or unplug: the mic or a stream went quiet (the cause of silence to report).
            from .diagnostics import emit_voice_outcome
            emit_voice_outcome("device_stalled", {})
        if device_event:
            # Let the burst of events for one plug or unplug finish first.
            if self._stop.wait(DEBOUNCE_SECS):
                return False
            self._changed.clear()
        return self._recover(reason)

    def _recover(self, reason: str) -> bool:
        log.warning("reopening the mic and speakers: %s", reason)
        try:
            names = self.device.reopen()
        except Exception as exc:  # noqa: BLE001 - no device yet: keep trying
            self._failures += 1
            wait = RETRY_SECS[min(self._failures - 1, len(RETRY_SECS) - 1)]
            self._next_try = self.clock() + wait
            log.warning("no usable microphone (%s); trying again in %ss", exc, wait)
            if self._failures == 1:
                emit_event("mic.lost", "audio", status="error", trace_id="", span_id="",
                           summary=f"no usable microphone ({str(exc)[:160]})", details={"reason": reason})
                self._tell("Nandi can't hear you",
                           "No microphone is available. Nandi keeps trying and will listen "
                           "again as soon as one is connected.",
                           "I've lost the microphone. I'll keep trying.", force=True)
            return False
        was_lost = self._failures > 0
        self._failures = 0
        self._next_try = 0.0
        self.recoveries += 1
        changed = names != self._names
        self._names = names
        log.info("mic and speakers reopened", extra={"reason": reason, **names})
        emit_event("mic.reopened", "audio", status="ok", trace_id="", span_id="",
                   summary=f"mic and speakers reopened: {reason}",
                   details={"reason": reason, "was_lost": was_lost, **names})
        print(f"[audio: {reason}; mic: {names.get('mic') or '?'}, "
              f"speakers: {names.get('speakers') or '?'}]", flush=True)
        if was_lost:   # after "I've lost the microphone": always say it's back
            self._tell("Nandi can hear you again", _say(names), f"I can hear you again. {_say(names)}",
                       force=True)
        elif changed:
            self._tell("Nandi switched microphone", f"{_say(names)} ({reason})", _say(names))
        return True

    def _tell(self, title: str, text: str, spoken: str | None, force: bool = False) -> None:
        if self.notify is None:
            return
        now = self.clock()
        if not force and now - self._last_notice < NOTIFY_EVERY_SECS:
            return
        self._last_notice = now
        try:
            self.notify(title, text, spoken)
        except Exception:  # noqa: BLE001 - a notification must never stop recovery
            log.exception("mic recovery notification failed")
