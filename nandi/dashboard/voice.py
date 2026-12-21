"""The dashboard's link to the voice process: live sound levels and the microphone mute.

The voice process serves its levels and mute on 127.0.0.1 (``nandi/voice/control.py``,
found through ``data/run/voice.json``). One background thread here follows its ``/stream``,
however many pages are open, keeps the latest snapshot and reconnects when voice restarts.
Pages get it through ``/api/voice/stream``; the mute goes the other way through
``set_muted``. Nothing is invented: when voice isn't running or doesn't answer, the snapshot
says so (``available: false`` with the reason), and the page shows that instead of a level.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from ..voice.control import VoiceClient

log = logging.getLogger(__name__)

RETRY_SECS = 1.0


class VoiceLink:
    def __init__(self, run_path: Path, *, read_timeout: float = 2.0):
        self.client = VoiceClient(run_path)
        self.read_timeout = read_timeout
        self._lock = threading.Lock()
        self._state: dict = {"available": False, "reason": "connecting"}
        self.seq = 0                    # bumps on every new snapshot; readers send on change
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "VoiceLink":
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="dashboard-voice", daemon=True)
                self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state, seq=self.seq)

    def _set(self, state: dict) -> None:
        with self._lock:
            if state.get("available") or state != self._state:
                self._state = state
                self.seq += 1

    def _run(self) -> None:
        while not self._stop.is_set():
            if self.client.target() is None:
                self._set({"available": False, "reason": "voice isn't running"})
            else:
                try:
                    with self.client.stream(timeout=self.read_timeout) as resp:
                        for raw in resp:
                            if self._stop.is_set():
                                return
                            line = raw.decode("utf-8", "replace").strip()
                            if line.startswith("data:"):
                                payload = json.loads(line[5:])
                                if isinstance(payload, dict):
                                    self._set({"available": True, **payload})
                except (OSError, ValueError, TypeError) as exc:
                    # The socket error is for the log; the page gets plain words.
                    log.debug("voice control stream: %s", exc)
                    self._set({"available": False, "reason": "voice isn't answering"})
                else:
                    self._set({"available": False, "reason": "voice stopped"})
            self._stop.wait(RETRY_SECS)

    def set_muted(self, muted: bool) -> tuple[int, dict]:
        """Ask voice to mute or unmute; (status, the new state or an error). Never raises."""
        status, body = self.client.request("POST", "/mute", {"muted": bool(muted), "by": "dashboard"})
        if status == 503:
            body = {"error": "Voice isn't running, so there is no microphone to mute. "
                             "Start it with python -m nandi start."}
        elif status == 200:
            self._set({"available": True, **body, "ts": body.get("ts", time.time())})
        return status, body
