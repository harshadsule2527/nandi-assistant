"""System controls: volume, media playback, screen brightness and locking the PC.

Short, everyday commands take the fast path (no model call, about a tenth of a second):
    "volume 40" / "set the volume to forty percent" / "volume to max"
    "volume up" / "turn the volume down by 20" / "louder" / "thoda volume kam karo"
    "mute" / "unmute" / "what's the volume"
    "pause" / "play" / "resume the music" / "next song" / "skip" / "previous track"
    "what's playing" / "what song is this"
    "brightness 70" / "brightness up" / "dim the screen" / "what's the brightness"
    "lock my PC"
Each pattern has to match the whole request, so anything longer ("play despacito on
youtube", "set volume to 40 and open chrome") goes to the model, which can still call the
same functions. Spoken numbers ("forty five percent") are turned into digits by ``text2num``.

Everything is local Windows APIs, nothing goes online:
* volume and mute: Windows Core Audio through ``pycaw``, on the current default speakers
  (so it follows you to headphones);
* media: the Windows media session (``winrt`` ``GlobalSystemMediaTransportControlsSessionManager``,
  the one behind the volume flyout's player), so "pause" really pauses and never toggles
  playback back on. With no app reporting a session, play / next / previous fall back to the
  keyboard's media keys; pause does not, since that key would start playback instead;
* brightness: ``screen-brightness-control`` (laptop panels through WMI, external monitors
  through DDC/CI when the monitor allows it);
* locking: ``LockWorkStation``, the same as Win+L.

None of these needs a "yes": they change nothing that can't be changed straight back. Add
"lock_pc" to ``[confirmation] require_for`` in config/permissions.toml to have locking
confirmed. Install with ``uv pip install -e ".[system]"``; without it the tool says so.
"""

from __future__ import annotations

import ctypes
import re
import sys
import warnings
from dataclasses import dataclass
from typing import Callable, Protocol

from ..logging_setup import get_logger
from .base import Tool, ToolResult, function_spec
from .com_worker import ReplaceableWorker

log = get_logger("nandi.tools.system_control")

DEFAULT_STEP = 10          # percent, for "volume up" / "brightness down" with no amount
CALL_TIMEOUT = 10.0        # seconds a Windows call may take before Nandi gives up on it
INSTALL_HINT = 'This needs the system extra: uv pip install -e ".[system]"'


# -- backend -----------------------------------------------------------------------------

@dataclass
class MediaState:
    """What the system media session reports. ``status`` is "playing", "paused",
    "stopped" or another lower-case Windows status name."""
    status: str
    title: str = ""
    artist: str = ""
    app: str = ""


class BrightnessUnsupported(Exception):
    """No display here lets its brightness be read or changed from software."""


class SystemBackend(Protocol):
    def get_volume(self) -> tuple[int, bool]: ...           # (percent, muted)
    def set_volume(self, percent: int) -> None: ...
    def set_mute(self, muted: bool) -> None: ...
    def media_state(self) -> MediaState | None: ...         # None: no app reports a session
    def media_command(self, action: str) -> bool: ...       # play/pause/next/previous via the session
    def media_key(self, action: str) -> None: ...           # play_pause/next/previous key press
    def get_brightness(self) -> int: ...
    def set_brightness(self, percent: int) -> None: ...
    def lock(self) -> None: ...


# Virtual-key codes of the keyboard's media keys.
_MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1}
_KEYEVENTF_EXTENDEDKEY = 0x1
_KEYEVENTF_KEYUP = 0x2


class WindowsSystemBackend:
    """The real Windows calls. They all run on one long-lived worker thread: Core Audio
    needs COM initialised on the calling thread, and the media session's async calls need
    a thread with no asyncio loop of its own (Pipecat's voice pipeline runs one on the
    threads tools may be called from)."""

    def __init__(self, timeout: float = CALL_TIMEOUT):
        self.timeout = timeout
        self._worker = ReplaceableWorker(
            prefix="nandi-system",
            initializer=self._init_thread,
            timeout=timeout,
        )

    @staticmethod
    def _init_thread() -> None:
        # Single-threaded apartment, the mode comtypes itself picks when it's first imported
        # (on whichever thread that happens). Asking for it again is harmless (S_FALSE),
        # whereas asking for another mode fails once the thread has one.
        import comtypes
        comtypes.CoInitialize()

    def _call(self, fn: Callable, *args):
        return self._worker.call(fn, *args)

    # volume ----------------------------------------------------------------------------
    @staticmethod
    def _endpoint():
        from pycaw.pycaw import AudioUtilities
        # Asked afresh every call: the default speakers change when headphones go in.
        speakers = AudioUtilities.GetSpeakers()
        if speakers is None:
            raise OSError("no audio output device is available")
        return speakers.EndpointVolume

    def get_volume(self) -> tuple[int, bool]:
        def get():
            ep = self._endpoint()
            return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())
        return self._call(get)

    def set_volume(self, percent: int) -> None:
        self._call(lambda: self._endpoint().SetMasterVolumeLevelScalar(percent / 100, None))

    def set_mute(self, muted: bool) -> None:
        self._call(lambda: self._endpoint().SetMute(int(muted), None))

    # media -----------------------------------------------------------------------------
    @staticmethod
    def _session_call(work):
        import asyncio

        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )

        async def go():
            manager = await Manager.request_async()
            return await work(manager.get_current_session())
        return asyncio.run(go())

    def media_state(self) -> MediaState | None:
        async def read(session):
            if session is None:
                return None
            status = session.get_playback_info().playback_status.name.lower()
            try:
                props = await session.try_get_media_properties_async()
                title, artist = props.title or "", props.artist or ""
            except OSError:  # some players don't share what's playing
                title = artist = ""
            return MediaState(status, title, artist, session.source_app_user_model_id or "")
        return self._call(self._session_call, read)

    def media_command(self, action: str) -> bool:
        async def send(session):
            if session is None:
                return False
            call = {"play": session.try_play_async, "pause": session.try_pause_async,
                    "next": session.try_skip_next_async,
                    "previous": session.try_skip_previous_async}[action]
            return bool(await call())
        return self._call(self._session_call, send)

    def media_key(self, action: str) -> None:
        vk = _MEDIA_KEYS[action]

        def press():
            user32 = ctypes.windll.user32
            user32.keybd_event(vk, 0, _KEYEVENTF_EXTENDEDKEY, 0)
            user32.keybd_event(vk, 0, _KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP, 0)
        self._call(press)

    # brightness ------------------------------------------------------------------------
    @staticmethod
    def _sbc():
        with warnings.catch_warnings():  # its wmi dependency has invalid escapes in docstrings
            warnings.simplefilter("ignore", SyntaxWarning)
            import screen_brightness_control
        return screen_brightness_control

    def get_brightness(self) -> int:
        def get():
            sbc = self._sbc()
            try:
                values = [v for v in sbc.get_brightness() if v is not None]
            except sbc.ScreenBrightnessError as exc:
                raise BrightnessUnsupported(str(exc)) from exc
            if not values:
                raise BrightnessUnsupported("no display reported its brightness")
            return int(values[0])
        return self._call(get)

    def set_brightness(self, percent: int) -> None:
        def put():
            sbc = self._sbc()
            try:
                sbc.set_brightness(percent)  # every display that allows it
            except sbc.ScreenBrightnessError as exc:
                raise BrightnessUnsupported(str(exc)) from exc
        self._call(put)

    # lock ------------------------------------------------------------------------------
    def lock(self) -> None:
        if not ctypes.windll.user32.LockWorkStation():
            raise ctypes.WinError()


# -- understanding requests ----------------------------------------------------------------

def _digits(text: str) -> str:
    """Spoken numbers to digits: "forty five percent" -> "45 percent"."""
    try:
        from text_to_num import alpha2digit
    except ImportError:
        return text
    return alpha2digit(text, "en")


def _normalize(text: str) -> str:
    t = text.lower().replace("’", "'").replace("per cent", "percent")
    t = _digits(t)
    t = re.sub(r"[,.!?]+", " ", t)
    t = re.sub(r"^\s*(?:(?:hey|hi|ok|okay)\s+)?nandi\s+", "", t)
    return re.sub(r"\s+", " ", t).strip()


_PCT = r"\s*(?:%|percent)?"
_AMOUNT = (r"(?:\s+by\s+\d{1,3}" + _PCT + r"|\s+a\s+(?:bit|little)(?:\s+(?:more|bit))?)?")
# "by N" is read back by _BY in parse(); "a bit" is a normal step
_BY = re.compile(r"\bby\s+(\d{1,3})\b")
_LEVEL = r"(?:a\s+)?(?P<n>\d{1,3}|max(?:imum)?|full|min(?:imum)?|zero)" + _PCT
_THE = r"(?:the\s+)?"
_VOL = r"(?:volume|sound)"
_BRIGHT = r"(?:(?:screen|display)\s+)?brightness"
_HI_UP = r"badhao|badha\s+do|badhaa\s+do|zyada|jyada|ziada|tez"
_HI_DOWN = r"kam|dheere|dhire|dheema"
_HI_END = r"(?:\s+(?:karo|kar\s+do|kardo|karna|kijiye|do))?"


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


# (kind, action, pattern). Patterns are tried on the whole normalised request.
_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    # volume
    ("volume", "set", _rx(rf"(?:(?:set|change|put|turn|make)\s+)?{_THE}{_VOL}(?:\s+level)?"
                          rf"(?:\s+(?:up|down))?(?:\s+(?:to|at))?\s+{_THE}{_LEVEL}")),
    ("volume", "up", _rx(rf"(?:turn|crank|put)\s+{_THE}{_VOL}\s+up{_AMOUNT}"
                         rf"|{_VOL}\s+up{_AMOUNT}"
                         rf"|(?:increase|raise|boost)\s+{_THE}{_VOL}{_AMOUNT}"
                         rf"|(?:make\s+it\s+|a\s+(?:bit|little)\s+|bit\s+)?louder"
                         rf"|(?:thoda\s+)?(?:{_VOL}|awaaz|awaz|aawaz)\s+(?:{_HI_UP}){_HI_END}")),
    ("volume", "down", _rx(rf"(?:turn|put)\s+{_THE}{_VOL}\s+down{_AMOUNT}"
                           rf"|{_VOL}\s+down{_AMOUNT}"
                           rf"|(?:decrease|lower|reduce|drop)\s+{_THE}{_VOL}{_AMOUNT}"
                           rf"|(?:make\s+it\s+|a\s+(?:bit|little)\s+|bit\s+)?(?:quieter|softer)"
                           rf"|(?:thoda\s+)?(?:{_VOL}|awaaz|awaz|aawaz)\s+(?:{_HI_DOWN}){_HI_END}")),
    ("volume", "mute", _rx(r"mute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers?|pc|computer))?")),
    ("volume", "unmute", _rx(r"un-?mute(?:\s+(?:the\s+)?(?:volume|sound|audio|speakers?|pc|computer))?")),
    ("volume", "get", _rx(rf"what(?:'s|\s+is)\s+{_THE}{_VOL}(?:\s+level)?(?:\s+(?:at|set\s+to|now))?"
                          r"|how\s+loud\s+is\s+it")),
    # media
    ("media", "pause", _rx(r"pause(?:\s+(?:the\s+)?(?:music|song|track|video|media|playback|it))?"
                           r"|stop\s+(?:the\s+)?(?:music|song|video|playback|media)")),
    ("media", "play", _rx(r"(?:play|resume|unpause)(?:\s+(?:the\s+)?(?:music|song|track|video|media|playback|it))?"
                          r"|continue\s+(?:the\s+)?(?:music|song|track|video|playback)")),
    ("media", "next", _rx(r"(?:(?:play|skip\s+to|go\s+to)\s+)?(?:the\s+)?next\s+(?:song|track|video)"
                          r"|skip(?:\s+(?:this|it|the\s+song|this\s+(?:song|track|video)))?")),
    ("media", "previous", _rx(r"(?:(?:play|go\s+back\s+to|go\s+to)\s+)?(?:the\s+)?(?:previous|last)\s+(?:song|track|video)"
                              r"|go\s+back\s+(?:a|one)\s+(?:song|track)")),
    ("media", "now_playing", _rx(r"what(?:'s|\s+is)\s+(?:this|the)\s+(?:song|track)(?:\s+called)?"
                                 r"|what(?:'s|\s+is)\s+playing(?:\s+now)?"
                                 r"|what\s+song\s+is\s+(?:this|playing)")),
    # brightness
    ("brightness", "set", _rx(rf"(?:(?:set|change|put|turn|make)\s+)?{_THE}{_BRIGHT}"
                              rf"(?:\s+(?:up|down))?(?:\s+(?:to|at))?\s+{_THE}{_LEVEL}")),
    ("brightness", "up", _rx(rf"(?:turn\s+)?{_THE}{_BRIGHT}\s+up{_AMOUNT}"
                             rf"|(?:increase|raise|boost)\s+{_THE}{_BRIGHT}{_AMOUNT}"
                             r"|(?:make\s+)?(?:the\s+)?screen\s+brighter")),
    ("brightness", "down", _rx(rf"(?:turn\s+)?{_THE}{_BRIGHT}\s+down{_AMOUNT}"
                               rf"|(?:decrease|lower|reduce|dim)\s+{_THE}{_BRIGHT}{_AMOUNT}"
                               r"|dim\s+(?:the\s+)?screen|(?:make\s+)?(?:the\s+)?screen\s+(?:dimmer|darker)")),
    ("brightness", "get", _rx(rf"what(?:'s|\s+is)\s+{_THE}{_BRIGHT}(?:\s+level)?(?:\s+(?:at|set\s+to|now))?")),
    # lock
    ("lock", "lock", _rx(r"lock\s+(?:my\s+|the\s+|this\s+)?"
                         r"(?:pc|computer|laptop|screen|system|workstation|windows|machine)")),
]

_WORD_LEVELS = {"max": 100, "maximum": 100, "full": 100, "min": 0, "minimum": 0, "zero": 0}


def parse(text: str) -> dict | None:
    """``{"kind", "action", "level"}`` for a whole-sentence system command, else None.
    ``level`` is the target for "set" and the amount for "up"/"down" (None = default)."""
    t = _normalize(text)
    for kind, action, rx in _RULES:
        m = rx.fullmatch(t)
        if m is None:
            continue
        level = None
        if action == "set":
            raw = m.group("n")
            level = _WORD_LEVELS[raw] if raw in _WORD_LEVELS else int(raw)
        elif action in ("up", "down"):
            by = _BY.search(t)
            level = int(by.group(1)) if by else None
        return {"kind": kind, "action": action, "level": level}
    return None


# -- the tool ------------------------------------------------------------------------------

_ACTIONS = {
    "volume": ("set", "up", "down", "mute", "unmute", "get"),
    "media": ("play", "pause", "next", "previous", "now_playing"),
    "brightness": ("set", "up", "down", "get"),
    "lock": ("lock",),
}
_FUNCTION_KIND = {"set_volume": "volume", "control_media": "media",
                  "set_brightness": "brightness", "lock_pc": "lock"}


def _number(value) -> int | None:
    """A model's numeric argument ("30", 30.0, "") as an int, or None if it left it out."""
    if value in ("", None):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        raise ValueError(f"not a number: {value!r}") from None


def _clamp(n: int) -> int:
    return max(0, min(100, n))


class SystemControlTool(Tool):
    name = "system_control"
    description = "Volume, media playback, screen brightness and locking the PC."
    confirm_action = None

    def __init__(self, backend: SystemBackend | None = None, step: int = DEFAULT_STEP):
        self.backend = backend or WindowsSystemBackend()
        self.step = step

    # matching ----------------------------------------------------------------------------
    def match(self, text: str) -> dict | None:
        return parse(text)

    def functions(self) -> list[dict]:
        # Two numbers, so "down to 30" (a target) and "down by 30" (an amount) can't be mixed up.
        numbers = {"level": {"type": "integer", "description": "The percent (0-100) to end up "
                             "at, e.g. 30 for 'to 30'."},
                   "by": {"type": "integer", "description": "For up/down: how many percent to "
                          "change by, e.g. 20 for 'by 20'. Leave out for a normal step."}}
        return [
            function_spec("set_volume", "Change or read the PC's speaker volume, or mute/unmute it.",
                          {"action": {"type": "string", "enum": list(_ACTIONS["volume"])},
                           **numbers}, ["action"]),
            function_spec("control_media", "Control whatever is playing on the PC (music, videos): "
                          "play, pause, next or previous track, or say what's playing.",
                          {"action": {"type": "string", "enum": list(_ACTIONS["media"])}}, ["action"]),
            function_spec("set_brightness", "Change or read the screen brightness.",
                          {"action": {"type": "string", "enum": list(_ACTIONS["brightness"])},
                           **numbers}, ["action"]),
            function_spec("lock_pc", "Lock the PC (like Win+L).", {}),
        ]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        kind = _FUNCTION_KIND.get(function)
        if kind is None:
            return None
        action = "lock" if kind == "lock" else str(arguments.get("action", "")).strip().lower()
        if action not in _ACTIONS[kind]:
            return None
        try:
            target, by = _number(arguments.get("level")), _number(arguments.get("by"))
        except ValueError:
            return None
        if action in ("up", "down"):
            if by is None and target is not None:
                # "Bring the sound down to 30": a level to end at, whichever way that is.
                return {"kind": kind, "action": "set", "level": target}
            return {"kind": kind, "action": action, "level": by}
        if action == "set":
            return None if target is None else {"kind": kind, "action": "set", "level": target}
        return {"kind": kind, "action": action, "level": None}

    # checks ------------------------------------------------------------------------------
    def confirm_action_for(self, args: dict) -> str | None:
        return "lock_pc" if args.get("kind") == "lock" else None

    def validate(self, args: dict) -> ToolResult | None:
        level = args.get("level")
        if level is None:
            return None
        if args.get("action") == "set" and not 0 <= level <= 100:
            return ToolResult(False, "That has to be between 0 and 100 percent.")
        if args.get("action") in ("up", "down") and not 1 <= level <= 100:
            return ToolResult(False, "Say how much, between 1 and 100 percent.")
        return None

    def describe(self, args: dict) -> str:
        kind, action, level = args["kind"], args["action"], args.get("level")
        if kind == "lock":
            return "lock the PC"
        if action == "set":
            return f"set the {kind} to {level}%"
        if action in ("up", "down"):
            return f"turn the {kind} {action} by {level or self.step} percentage points"
        return f"{action.replace('_', ' ')} ({kind})"

    # running -----------------------------------------------------------------------------
    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        if sys.platform != "win32" and isinstance(self.backend, WindowsSystemBackend):
            return ToolResult(False, "I can only do that on Windows.")
        handler = {"volume": self._volume, "media": self._media,
                   "brightness": self._brightness, "lock": self._lock}[args["kind"]]
        try:
            return handler(args["action"], args.get("level"))
        except ImportError as exc:
            log.warning("system control library missing: %s", exc)
            return ToolResult(False, f"I can't do that yet. {INSTALL_HINT}")
        except BrightnessUnsupported as exc:
            log.info("brightness unsupported: %s", exc)
            return ToolResult(False, "This screen doesn't let me change its brightness.")
        except TimeoutError:
            return ToolResult(False, "Windows didn't respond in time. Try again in a moment.")
        except (OSError, RuntimeError) as exc:
            log.warning("system control %s failed: %s", args, exc)
            return ToolResult(False, f"That didn't work: {exc}")
        except Exception as exc:  # noqa: BLE001 - COMError from pycaw/winrt/wmi
            if type(exc).__name__ == "COMError":
                log.warning("system control COM error %s: %s", args, exc)
                return ToolResult(False, f"Windows audio/display error: {exc}")
            raise

    def _volume(self, action: str, level: int | None) -> ToolResult:
        current, muted = self.backend.get_volume()
        if action == "get":
            return ToolResult(True, f"The volume is at {current}%" + (", and muted." if muted else "."),
                              {"volume": current, "muted": muted})
        if action == "mute":
            if muted:
                return ToolResult(True, "It's already muted.", {"muted": True})
            self.backend.set_mute(True)
            return ToolResult(True, "Muted.", {"muted": True})
        if action == "unmute":
            if not muted:
                return ToolResult(True, f"It isn't muted. The volume is at {current}%.",
                                  {"volume": current, "muted": False})
            self.backend.set_mute(False)
            return ToolResult(True, f"Unmuted. The volume is at {current}%.",
                              {"volume": current, "muted": False})
        target = level if action == "set" else _clamp(
            current + (level or self.step) * (1 if action == "up" else -1))
        should_unmute = muted and action != "down" and target != 0
        if should_unmute:  # asking for sound means wanting to hear it
            self.backend.set_mute(False)
        if target == current and not should_unmute:
            edge = {100: "already at maximum", 0: "already at zero"}.get(current, f"already at {current}%")
            return ToolResult(True, f"The volume is {edge}.", {"volume": current})
        self.backend.set_volume(target)
        return ToolResult(True, f"Volume at {target}%.", {"volume": target})

    def _media(self, action: str, level: int | None) -> ToolResult:
        state = self.backend.media_state()
        if action == "now_playing":
            if state is None or state.status not in ("playing", "paused"):
                return ToolResult(True, "Nothing is playing right now.", {"playing": False})
            if not state.title:
                return ToolResult(True, "Something is playing, but the app doesn't say what.",
                                  {"playing": state.status == "playing"})
            song = state.title + (f" by {state.artist}" if state.artist else "")
            paused = " It's paused." if state.status == "paused" else ""
            return ToolResult(True, f"This is {song}.{paused}",
                              {"title": state.title, "artist": state.artist, "status": state.status})
        if state is None:
            if action == "pause":
                return ToolResult(True, "Nothing is playing right now.", {"playing": False})
            self.backend.media_key("play_pause" if action == "play" else action)
            return ToolResult(True, f"I pressed {action}.", {"via": "media_key"})
        if action == "pause" and state.status != "playing":
            return ToolResult(True, "It's already paused." if state.status == "paused"
                              else "Nothing is playing right now.", {"status": state.status})
        if action == "play" and state.status == "playing":
            return ToolResult(True, "It's already playing.", {"status": state.status})
        if not self.backend.media_command(action):
            return ToolResult(False, f"The player didn't accept {action}.", {"via": "session"})
        said = {"play": "Playing.", "pause": "Paused.", "next": "Next track.",
                "previous": "Previous track."}[action]
        return ToolResult(True, said, {"via": "session"})

    def _brightness(self, action: str, level: int | None) -> ToolResult:
        current = self.backend.get_brightness()
        if action == "get":
            return ToolResult(True, f"The brightness is at {current}%.", {"brightness": current})
        target = level if action == "set" else _clamp(
            current + (level or self.step) * (1 if action == "up" else -1))
        if target == current:
            edge = {100: "already at maximum", 0: "already at zero"}.get(current, f"already at {current}%")
            return ToolResult(True, f"The brightness is {edge}.", {"brightness": current})
        self.backend.set_brightness(target)
        return ToolResult(True, f"Brightness at {target}%.", {"brightness": target})

    def _lock(self, action: str, level: int | None) -> ToolResult:
        self.backend.lock()
        return ToolResult(True, "Locking the PC.", {})
