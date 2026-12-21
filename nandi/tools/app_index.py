"""Index of installed applications, so Nandi can open any app by name.

Sources, highest priority first:
  1. ``[apps.allow]`` in config/permissions.toml: your own names / nicknames;
  2. built-ins that ship with Windows (notepad, calculator, paint, ...);
  3. ``Get-StartApps``: every app in the Start menu, desktop and Store apps
     alike, launched through ``shell:AppsFolder\\<AppID>``;
  4. Start-menu shortcuts (.lnk), which also let Nandi pass a file to the app.

Names listed in ``[apps] deny`` are never opened. The index is built once in
the background and refreshed when a lookup misses.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger
from .fuzzy import best_match, normalize

log = get_logger("nandi.tools.app_index")

# Spoken nicknames -> the name to look up.
NICKNAMES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "chrome": "google chrome", "edge": "microsoft edge", "browser": "microsoft edge",
    "explorer": "file explorer", "files": "file explorer", "my computer": "file explorer",
    "this pc": "file explorer", "word": "word", "excel": "excel", "powerpoint": "powerpoint",
    "store": "microsoft store", "terminal": "terminal", "cmd": "command prompt",
    "calc": "calculator", "task manager": "task manager", "control panel": "control panel",
    "whatsapp": "whatsapp", "teams": "microsoft teams",
}

BUILTINS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "file explorer": "explorer.exe",
    "command prompt": "cmd.exe",
    "task manager": "taskmgr.exe",
    "control panel": "control.exe",
    "settings": "ms-settings:",
    "snipping tool": "ms-screenclip:",
}

# Start-menu entries that are not apps you'd want to "open".
_JUNK = ("uninstall", "readme", "read me", "release notes", "documentation", "website",
         "license", "help", "manual", "changelog", "support")

_REFRESH_AFTER = 300.0  # seconds before a lookup miss triggers a rebuild


def spoken_name(name: str) -> str:
    """How you'd say an app's name: no brackets, version numbers or symbols
    ("Python 3.12 (64-bit)" -> "Python", "Notepad++" -> "Notepad")."""
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", name)
    s = " ".join(w for w in re.split(r"[\s_]+", s) if not re.search(r"\d", w))
    s = re.sub(r"[^A-Za-z' ]+", " ", s)
    return " ".join(s.split())


@dataclass
class AppEntry:
    name: str    # display name ("Google Chrome")
    target: str  # exe path, .lnk, URI or shell:AppsFolder\<AppID>
    source: str  # "alias" | "builtin" | "startapps" | "shortcut"


def _start_menu_dirs() -> list[Path]:
    dirs = []
    for env in ("PROGRAMDATA", "APPDATA"):
        base = os.environ.get(env)
        if base:
            dirs.append(Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return [d for d in dirs if d.exists()]


def _scan_shortcuts() -> dict[str, AppEntry]:
    out: dict[str, AppEntry] = {}
    for base in _start_menu_dirs():
        for lnk in base.rglob("*.lnk"):
            out.setdefault(normalize(lnk.stem), AppEntry(lnk.stem, str(lnk), "shortcut"))
    return out


def _scan_start_apps() -> dict[str, AppEntry]:
    """Every Start-menu app via PowerShell's Get-StartApps (~1s, Windows only)."""
    if sys.platform != "win32":
        return {}
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
             "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        rows = json.loads(proc.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("Get-StartApps failed: %s", exc)
        return {}
    if isinstance(rows, dict):
        rows = [rows]
    out: dict[str, AppEntry] = {}
    for row in rows:
        name, app_id = (row.get("Name") or "").strip(), (row.get("AppID") or "").strip()
        if name and app_id:
            out.setdefault(normalize(name), AppEntry(name, f"shell:AppsFolder\\{app_id}", "startapps"))
    return out


def _is_junk(key: str) -> bool:
    return any(word in key for word in _JUNK)


class AppIndex:
    def __init__(self, aliases: dict[str, str] | None = None, deny: list[str] | None = None,
                 scanners=None, background: bool = True):
        self.aliases = {normalize(k): v for k, v in (aliases or {}).items()}
        self.deny = [normalize(d) for d in (deny or [])]
        self._scanners = scanners if scanners is not None else [_scan_start_apps, _scan_shortcuts]
        self._entries: dict[str, AppEntry] = {}
        self._shortcuts: dict[str, AppEntry] = {}
        self._built_at = 0.0
        self._lock = threading.Lock()
        self._ready = threading.Event()
        if background:
            threading.Thread(target=self.rebuild, name="nandi-app-index", daemon=True).start()
        else:
            self.rebuild()

    def rebuild(self) -> None:
        entries: dict[str, AppEntry] = {}
        shortcuts: dict[str, AppEntry] = {}
        for scan in self._scanners:
            try:
                found = scan()
            except Exception:  # noqa: BLE001 - one broken source must not kill the index
                log.exception("app scan %s failed", getattr(scan, "__name__", scan))
                continue
            for key, entry in found.items():
                if _is_junk(key):
                    continue
                entries.setdefault(key, entry)
                if entry.source == "shortcut":
                    shortcuts.setdefault(key, entry)
        for key, target in BUILTINS.items():
            entries[key] = AppEntry(key.title(), target, "builtin")
        for key, target in self.aliases.items():
            entries[key] = AppEntry(key, target, "alias")
        with self._lock:
            self._entries, self._shortcuts = entries, shortcuts
            self._built_at = time.monotonic()
        self._ready.set()
        log.info("app index built: %d apps", len(entries))

    def names(self) -> list[str]:
        self._ready.wait(timeout=25)
        with self._lock:
            return sorted(e.name for e in self._entries.values())

    def spoken_names(self) -> list[str]:
        """Every app name as you'd say it, plus the spoken nicknames: what speech recognition
        listens harder for. Never waits: empty until the index has been built once (it is
        read for every stretch of speech)."""
        with self._lock:
            names = [e.name for e in self._entries.values()]
        if not names:
            return []
        return sorted(({spoken_name(n) for n in names} | set(NICKNAMES)) - {""})

    def is_denied(self, name: str) -> bool:
        key = normalize(name)
        return any(key == d or best_match(key, [d], cutoff=90, cover_query=False) for d in self.deny)

    def find(self, spoken: str, cutoff: float = 80.0) -> AppEntry | None:
        """Best installed app for a spoken name, or None."""
        self._ready.wait(timeout=25)
        hit = self._find(spoken, cutoff)
        if hit is None and time.monotonic() - self._built_at > _REFRESH_AFTER:
            self.rebuild()  # newly installed app?
            hit = self._find(spoken, cutoff)
        return hit

    def find_exact(self, spoken: str) -> AppEntry | None:
        """The app ``spoken`` names exactly (an app, one of your aliases or a nickname such
        as "my computer"), with no fuzzy matching; None otherwise."""
        self._ready.wait(timeout=25)
        key = self._key(spoken)
        with self._lock:
            return self._entries.get(key)

    @staticmethod
    def _key(spoken: str) -> str:
        key = normalize(spoken)
        for suffix in (" app", " application", " program"):
            if key.endswith(suffix):
                key = key[: -len(suffix)].strip()
        return normalize(NICKNAMES.get(key, key))

    def _find(self, spoken: str, cutoff: float) -> AppEntry | None:
        key = self._key(spoken)
        with self._lock:
            entries = dict(self._entries)
        if key in entries:
            return entries[key]
        match = best_match(key, entries.keys(), cutoff=cutoff)
        return entries[match[0]] if match else None

    def launch_target_for_file(self, entry: AppEntry) -> str | None:
        """An exe or .lnk that can be given a file argument, if one is known."""
        if entry.target.lower().endswith((".exe", ".lnk")):
            return entry.target
        with self._lock:
            shortcut = self._shortcuts.get(normalize(entry.name))
        return shortcut.target if shortcut else None
