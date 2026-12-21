"""The voice process's control channel: live sound levels and the microphone mute.

The dashboard (a separate process) needs two things only the voice process knows: how loud
your voice and Nandi's are right now, and whether the microphone is muted. Neither belongs in
``telemetry.db`` (ten samples a second would grow it forever and say nothing later), so the
voice process serves them itself, on 127.0.0.1 only:

    GET  /state    one snapshot: {"muted", "mic", "speaker", "muted_at", "muted_by", "ts"}
    GET  /stream   a snapshot every 100 ms (text/event-stream), for as long as you read it
    POST /mute     {"muted": true | false, "by": "dashboard"}  -> the new snapshot

Every request needs the per-run token from ``data/run/voice.json`` (written when the server
starts, with its port; only this user can read it), a local ``Host`` and no ``Origin`` header,
so a web page can't reach it (the same rule as ``nandi serve``).

The mute is real, not cosmetic: while muted, the pipeline replaces the mic audio with silence
right after the sound card (``MicGate`` in ``voice_pipecat``), so nothing reaches wake-word
detection or speech recognition. It is remembered in ``data/run/mic_muted.json``, so a voice
process that restarts (``nandi start`` restarts it after a crash) stays muted until you unmute,
from the dashboard or with ``python -m nandi mic on``.

Levels are 0..1 on a decibel scale (-60 dBFS is 0, full scale is 1), held at their peak and
released over ~150 ms, so a reader sampling every 100 ms never misses a syllable.
"""

from __future__ import annotations

import hmac
import json
import logging
import math
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger(__name__)

TOKEN_HEADER = "X-Nandi-Voice-Token"
STREAM_INTERVAL = 0.1     # seconds between snapshots on /stream
RELEASE_SECS = 0.15       # how fast a level falls back after a sound stops
FLOOR_DB = -60.0          # this quiet, or quieter, reads as 0
MAX_STREAMS = 4           # readers of /stream at once (the dashboard needs one)
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


def _host_name(raw: str) -> str:
    """Extract the hostname from a Host header, handling IPv6 literals like ``[::1]:8765``."""
    raw = (raw or "").strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        return raw[: end + 1] if end != -1 else raw
    return raw.rsplit(":", 1)[0]


def run_file(config) -> Path:
    return config.resolve_path("data/run/voice.json")


def mute_file(config) -> Path:
    return config.resolve_path("data/run/mic_muted.json")


def level_of(pcm: bytes) -> float:
    """Loudness of 16-bit mono PCM, 0..1 on a decibel scale."""
    import numpy as np

    if len(pcm) < 2:
        return 0.0
    x = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    rms = float(np.sqrt(np.mean(x * x))) / 32768.0
    if rms <= 0.0:
        return 0.0
    return min(1.0, max(0.0, (20.0 * math.log10(rms) - FLOOR_DB) / -FLOOR_DB))


# ---------------------------------------------------------------- the meter and the mute

class MuteStore:
    """Whether the mic is muted, kept on disk so a restart doesn't quietly unmute it."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {"muted": bool(data.get("muted")), "at": data.get("at"), "by": data.get("by")}
        except (OSError, ValueError, AttributeError):
            return {"muted": False, "at": None, "by": None}

    def write(self, muted: bool, by: str | None) -> dict:
        state = {"muted": bool(muted), "at": time.time(), "by": by}
        try:
            _write_private(self.path, state)
        except OSError:
            log.warning("couldn't save the mic mute to %s; it lasts until Nandi restarts", self.path,
                        exc_info=True)
        return state


class VoiceMeter:
    """Live levels and the mute, shared by the audio pipeline and the control server.

    ``mic()`` and ``speaker()`` are called for every audio frame (from the pipeline's loop),
    so they only take a lock and do arithmetic.
    """

    def __init__(self, store: MuteStore | None = None, clock=time.monotonic):
        self._lock = threading.Lock()
        self._mute_lock = threading.Lock()
        self._clock = clock
        self._store = store
        saved = store.read() if store else {"muted": False, "at": None, "by": None}
        self._muted, self._muted_at, self._muted_by = saved["muted"], saved["at"], saved["by"]
        self._levels = {"mic": (0.0, 0.0), "speaker": (0.0, 0.0)}   # (peak, when)

    @property
    def muted(self) -> bool:
        return self._muted

    def mic(self, level: float) -> None:
        self._hit("mic", level)

    def speaker(self, level: float) -> None:
        self._hit("speaker", level)

    def _hit(self, which: str, level: float) -> None:
        now = self._clock()
        with self._lock:
            if level >= self._decayed(which, now):
                self._levels[which] = (level, now)

    def _decayed(self, which: str, now: float) -> float:
        peak, at = self._levels[which]
        return peak * math.exp(-max(0.0, now - at) / RELEASE_SECS)

    def set_muted(self, muted: bool, by: str | None = None) -> dict:
        muted = bool(muted)
        with self._mute_lock:
            with self._lock:
                changed = muted != self._muted
                self._muted = muted
                if changed:
                    self._levels["mic"] = (0.0, self._clock())
            if changed:
                saved = (self._store.write(muted, by)
                         if self._store else {"at": time.time(), "by": by})
                with self._lock:
                    self._muted_at, self._muted_by = saved["at"], saved["by"]
                log.info("microphone %s", "muted" if muted else "unmuted", extra={"by": by})
                try:
                    from ..observability import emit_event
                    emit_event("mic.muted" if muted else "mic.unmuted", "audio", status="ok",
                               trace_id="", span_id="",
                               summary=f"Microphone {'muted' if muted else 'unmuted'}"
                               + (f" from the {by}" if by else ""), details={"by": by})
                except Exception:  # noqa: BLE001
                    log.debug("could not emit mic mute event", exc_info=True)
                if muted:
                    try:
                        from .diagnostics import emit_voice_outcome
                        emit_voice_outcome("muted", {})   # why Nandi won't answer (never raises)
                    except Exception:  # noqa: BLE001
                        log.debug("could not report muted outcome", exc_info=True)
                print(f"[microphone {'muted: Nandi hears nothing until you unmute' if muted else 'on'}"
                      f"{f' (from the {by})' if by else ''}]", flush=True)
        return self.snapshot()

    def snapshot(self) -> dict:
        now = self._clock()
        with self._lock:
            return {"muted": self._muted, "mic": 0.0 if self._muted else round(self._decayed("mic", now), 3),
                    "speaker": round(self._decayed("speaker", now), 3),
                    "muted_at": self._muted_at if self._muted else None,
                    "muted_by": self._muted_by if self._muted else None, "ts": time.time()}


# ---------------------------------------------------------------- the server

class ControlServer:
    """Serves the meter on 127.0.0.1 (an OS-chosen port) and writes ``voice.json``."""

    def __init__(self, meter: VoiceMeter, run_path: Path, *, port: int = 0):
        self.meter = meter
        self.run_path = Path(run_path)
        self.token = secrets.token_urlsafe(24)
        self.stopping = threading.Event()
        self._streams = threading.BoundedSemaphore(MAX_STREAMS)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), _handler(self))
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread: threading.Thread | None = None

    def start(self) -> "ControlServer":
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="voice-control",
                                        kwargs={"poll_interval": 0.25}, daemon=True)
        self._thread.start()
        _write_private(self.run_path, {"port": self.port, "pid": os.getpid(), "token": self.token})
        log.info("voice control listening", extra={"port": self.port})
        return self

    def stop(self) -> None:
        self.stopping.set()
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2)
        try:
            if json.loads(self.run_path.read_text(encoding="utf-8")).get("pid") == os.getpid():
                self.run_path.unlink()
        except (OSError, ValueError):
            pass


def _handler(server: ControlServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 15

        def log_message(self, *args):   # requests aren't worth a log line each
            pass

        def _refuse(self) -> bool:
            host = _host_name(self.headers.get("Host", ""))
            if host not in _LOCAL_HOSTS:
                self._json(403, {"error": "unexpected Host header"})
            elif self.headers.get("Origin") is not None:
                self._json(403, {"error": "web pages can't use the voice control"})
            elif not hmac.compare_digest(self.headers.get(TOKEN_HEADER, ""), server.token):
                self._json(401, {"error": "missing or wrong token"})
            else:
                return False
            return True

        def _json(self, status: int, body: dict) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self._refuse():
                return
            if self.path == "/state":
                return self._json(200, server.meter.snapshot())
            if self.path != "/stream":
                return self._json(404, {"error": "no such path"})
            if not server._streams.acquire(blocking=False):
                return self._json(429, {"error": "too many readers"})
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                while not server.stopping.is_set():
                    self.wfile.write(f"data: {json.dumps(server.meter.snapshot())}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    server.stopping.wait(STREAM_INTERVAL)
            except (BrokenPipeError, ConnectionError, OSError):
                pass   # the reader went away
            finally:
                server._streams.release()

        def do_POST(self):
            if self._refuse():
                return
            if self.path != "/mute":
                return self._json(404, {"error": "no such path"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 1024:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                muted = body["muted"]
                if not isinstance(muted, bool):
                    raise ValueError
                by = str(body.get("by") or "")[:32] or None
            except (ValueError, KeyError, TypeError):
                return self._json(400, {"error": 'send {"muted": true} or {"muted": false}'})
            return self._json(200, server.meter.set_muted(muted, by=by))

    return Handler


def start_control(config, meter: VoiceMeter) -> ControlServer | None:
    """Start the control server for this voice run (``[voice] control``), or None."""
    if not config.get("voice", "control", default=True):
        return None
    try:
        return ControlServer(meter, run_file(config)).start()
    except OSError:
        log.warning("couldn't start the voice control (the dashboard won't see levels or the mute)",
                    exc_info=True)
        return None


# ---------------------------------------------------------------- clients (the dashboard, `nandi mic`)

class VoiceClient:
    """Talks to the running voice process through ``voice.json``."""

    def __init__(self, run_path: Path, timeout: float = 2.0):
        self.run_path = Path(run_path)
        self.timeout = timeout

    def target(self) -> dict | None:
        try:
            info = json.loads(self.run_path.read_text(encoding="utf-8"))
            return {"url": f"http://127.0.0.1:{int(info['port'])}", "token": str(info["token"])}
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def request(self, method: str, path: str, body: dict | None = None,
                timeout: float | None = None) -> tuple[int, dict]:
        """(HTTP status, body); 503 when voice isn't running or doesn't answer. Never raises."""
        t = self.target()
        if t is None:
            return 503, {"error": "voice isn't running"}
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(t["url"] + path, data=data, method=method,
                                     headers={TOKEN_HEADER: t["token"], "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            except ValueError:
                return exc.code, {"error": f"voice answered {exc.code}"}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return 503, {"error": f"voice isn't answering ({getattr(exc, 'reason', exc)})"}

    def stream(self, timeout: float = 2.0):
        """The open /stream response (read it line by line), or raises OSError."""
        t = self.target()
        if t is None:
            raise FileNotFoundError("voice isn't running")
        req = urllib.request.Request(t["url"] + "/stream", headers={TOKEN_HEADER: t["token"]})
        return urllib.request.urlopen(req, timeout=timeout)


def mic_command(config, action: str) -> int:
    """``python -m nandi mic on|off|status``."""
    client = VoiceClient(run_file(config))
    store = MuteStore(mute_file(config))
    if action == "status":
        status, state = client.request("GET", "/state")
        if status == 200:
            print("Microphone: " + _describe(state))
        else:
            saved = store.read()
            print(f"Voice isn't running. It will start with the microphone "
                  f"{'muted' if saved['muted'] else 'on'}.")
        return 0
    muted = action == "off"
    status, state = client.request("POST", "/mute", {"muted": muted, "by": "command line"})
    if status == 200:
        print("Microphone: " + _describe(state))
        return 0
    if status != 503:
        print(f"Couldn't change the microphone: {state.get('error', status)}")
        return 1
    store.write(muted, "command line")
    print(f"Voice isn't running. It will start with the microphone {'muted' if muted else 'on'}.")
    return 0


def _describe(state: dict) -> str:
    if not state.get("muted"):
        return "on. Nandi is listening."
    at = state.get("muted_at")
    when = time.strftime(" since %H:%M", time.localtime(at)) if at else ""
    by = f" (from the {state['muted_by']})" if state.get("muted_by") else ""
    return f"muted{when}{by}. Nandi hears nothing; turn it on with python -m nandi mic on."


def _write_private(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)   # only this user may read the token (best effort on Windows)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
