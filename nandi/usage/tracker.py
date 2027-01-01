"""The app usage sampler and its store.

Every ``[usage] interval_secs`` (5) the background job asks Windows which window is in
front, finds the program behind it and adds the time since the last look to that app,
for today and this hour. Time is not counted:

* when you've been idle (no keyboard or mouse) for ``[usage] idle_mins`` (2), unless
  something is playing (a video you're watching still counts; ``count_media_when_idle``);
* on the lock screen, the desktop and Windows' own panels (Start, search, the taskbar);
* for apps in ``[usage] ignore``;
* across a gap (the PC asleep, or another Nandi process taking over the job): the first look
  after one counts nothing.

Only the app's name is stored (from the program's own description, e.g. "Google Chrome";
``[usage.names]`` renames), never window titles, which can hold email subjects, chats or
file names. Rows older than ``[usage] keep_days`` are pruned daily. Only the Nandi process
that owns the background jobs samples (``nandi.health.owner``), so two open Nandis don't
count twice.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..logging_setup import get_logger
from ..windows import DESKTOP_CLASSES, AppNamer, describe_exe, window_class, window_process  # noqa: F401

log = get_logger("nandi.usage")

@dataclass
class UsageSettings:
    enabled: bool = True
    interval_secs: float = 5.0
    idle_mins: float = 2.0
    count_media_when_idle: bool = True
    keep_days: int = 90
    ignore: list[str] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_config(cls, config) -> "UsageSettings":
        u = config.get("usage", default={}) or {}
        d = cls()
        return cls(
            enabled=bool(u.get("enabled", d.enabled)),
            interval_secs=max(1.0, float(u.get("interval_secs", d.interval_secs))),
            idle_mins=float(u.get("idle_mins", d.idle_mins)),
            count_media_when_idle=bool(u.get("count_media_when_idle", d.count_media_when_idle)),
            keep_days=int(u.get("keep_days", d.keep_days)),
            ignore=[str(x) for x in (u.get("ignore") or [])],
            names={str(k).lower(): str(v) for k, v in (u.get("names") or {}).items()},
        )

    @staticmethod
    def db_path(config) -> Path:
        return config.resolve_path("data/app_usage.db")


# -- what's in front ------------------------------------------------------------------------

@dataclass(frozen=True)
class Foreground:
    name: str      # display name: "Google Chrome"
    exe: str       # program file stem, lower-case: "chrome"


def foreground(namer: AppNamer) -> Foreground | None:
    """The app in front, or None (nothing, the desktop, the lock screen, a Windows panel)."""
    if sys.platform != "win32":
        return None
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    if not hwnd or window_class(hwnd) in DESKTOP_CLASSES:
        return None
    owner = window_process(hwnd)
    if owner is None:
        return None
    name, stem = namer.name(owner[1])
    return Foreground(name, stem) if name else None


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input (0 off Windows)."""
    return input_idle_seconds() or 0.0


def input_idle_seconds() -> float | None:
    """Distinguish an unavailable sample from actual recent input."""
    if sys.platform != "win32":
        return None
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    # Both tick counts are 32-bit milliseconds that wrap every ~49.7 days.
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


def media_playing_probe() -> Callable[[], bool]:
    """A check for "something is playing" through the Windows media session (the system
    extra); without it, nothing counts as playing."""
    try:
        from ..tools.system_control import WindowsSystemBackend
    except ImportError:
        return lambda: False
    backend = WindowsSystemBackend(timeout=3.0)

    def playing() -> bool:
        try:
            state = backend.media_state()
        except Exception:  # noqa: BLE001 - winrt missing, Windows slow: treat as not playing
            return False
        return state is not None and state.status == "playing"
    return playing


# -- store ---------------------------------------------------------------------------------

class UsageStore:
    _SCHEMA = """
    CREATE TABLE IF NOT EXISTS usage (
        day     TEXT    NOT NULL,          -- local date, ISO
        hour    INTEGER NOT NULL,          -- local hour, 0-23
        app     TEXT    NOT NULL,          -- display name
        exe     TEXT    NOT NULL DEFAULT '',
        seconds REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (day, hour, app)
    );
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA synchronous=NORMAL")  # one tiny write every few seconds
            self._conn.executescript(self._SCHEMA)

    def add(self, when: dt.datetime, app: str, exe: str, seconds: float) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO usage (day, hour, app, exe, seconds) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(day, hour, app) DO UPDATE SET seconds = seconds + excluded.seconds, "
                "exe = excluded.exe",
                (when.date().isoformat(), when.hour, app, exe, float(seconds)))

    def totals(self, first: dt.date, last: dt.date) -> list[tuple[str, str, float]]:
        """(app, exe, seconds) for the days ``first``..``last``, most used first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT app, MAX(exe), SUM(seconds) AS s FROM usage WHERE day BETWEEN ? AND ? "
                "GROUP BY app ORDER BY s DESC", (first.isoformat(), last.isoformat())).fetchall()
        return [(a, e or "", float(s)) for a, e, s in rows]

    def known_apps(self) -> list[tuple[str, str]]:
        """Every (app, exe) recorded, for matching a spoken name."""
        with self._lock:
            return [(a, e or "") for a, e in self._conn.execute(
                "SELECT app, MAX(exe) FROM usage GROUP BY app").fetchall()]

    def first_day(self) -> dt.date | None:
        with self._lock:
            row = self._conn.execute("SELECT MIN(day) FROM usage").fetchone()
        return dt.date.fromisoformat(row[0]) if row and row[0] else None

    def prune(self, keep_days: int, today: dt.date | None = None) -> int:
        cutoff = ((today or dt.date.today()) - dt.timedelta(days=max(1, keep_days))).isoformat()
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM usage WHERE day < ?", (cutoff,)).rowcount

    def clear(self) -> int:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM usage").rowcount

    def close(self) -> None:
        with self._lock:
            self._conn.close()


# -- sampler -------------------------------------------------------------------------------

class UsageTracker:
    def __init__(self, store: UsageStore, settings: UsageSettings,
                 front: Callable[[], Foreground | None] | None = None,
                 idle: Callable[[], float] = idle_seconds,
                 playing: Callable[[], bool] | None = None,
                 clock: Callable[[], float] = time.time):
        self.store = store
        self.settings = settings
        namer = AppNamer(settings.names)
        self.front = front or (lambda: foreground(namer))
        self.idle = idle
        self._playing = playing
        self.clock = clock
        self._use_monotonic = clock is time.time
        self._last: float | None = None
        self._ignore = {x.lower() for x in settings.ignore}

    def _media_playing(self) -> bool:
        if not self.settings.count_media_when_idle:
            return False
        if self._playing is None:
            self._playing = media_playing_probe()
        return self._playing()

    def sample(self) -> Foreground | None:
        """One look: the app it counted time for, or None."""
        tick = time.monotonic() if self._use_monotonic else self.clock()
        last, self._last = self._last, tick
        if last is None:
            return None
        elapsed = tick - last
        if elapsed <= 0 or elapsed > self.settings.interval_secs * 3:
            return None  # asleep, or the job just moved here from another Nandi: don't guess
        app = self.front()
        if app is None or app.name.lower() in self._ignore or app.exe in self._ignore:
            return None
        if self.idle() >= self.settings.idle_mins * 60 and not self._media_playing():
            return None
        wall = time.time() if self._use_monotonic else tick
        self.store.add(dt.datetime.fromtimestamp(wall), app.name, app.exe, elapsed)
        return app

    def pause(self) -> None:
        """Forget the last look (this process stopped owning the job)."""
        self._last = None


def schedule_usage(config, sched, guard) -> UsageTracker | None:
    """Sample every ``interval_secs`` in the owning Nandi process, and prune daily."""
    settings = UsageSettings.from_config(config)
    if not settings.enabled or sys.platform != "win32":
        return None
    try:
        import psutil  # noqa: F401
    except ImportError:
        log.warning('app usage tracking is off: psutil is missing (uv pip install -e ".[usage]")')
        return None
    tracker = UsageTracker(UsageStore(UsageSettings.db_path(config)), settings)

    def sample() -> None:
        if guard(lambda: True)() is None:   # another Nandi process owns the background jobs
            tracker.pause()
            return
        tracker.sample()
    sched.every("app-usage", settings.interval_secs, sample)
    prune = guard(lambda: tracker.store.prune(settings.keep_days))
    sched.cron("app-usage-prune", "23 3 * * *", prune)
    sched.once("app-usage-prune-startup", 90, prune)
    return tracker
