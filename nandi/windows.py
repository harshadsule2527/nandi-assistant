"""Top-level windows on Windows: which program owns one, and what to call that program.

Shared by app usage (``nandi.usage``: which app is in front) and desktop clicks
(``nandi.tools.desktop_click``: which window to click in). Plain Win32 through ctypes,
psutil for the program, and the program's own version info (pywin32) for its name.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from pathlib import Path
from typing import Callable

# Windows' own surfaces: in front for a moment while you open Start or search, never "an app".
SHELL_PROGRAMS = {"lockapp", "logonui", "searchhost", "searchapp", "startmenuexperiencehost",
                  "shellexperiencehost", "textinputhost", "shellhost", "screenclippinghost",
                  "applicationframehost"}
DESKTOP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
# Where the program's own description is unhelpful.
_NAMES = {
    "explorer": "File Explorer",
    "windowsterminal": "Windows Terminal",
    "whatsapp.root": "WhatsApp",
    "whatsapp": "WhatsApp",
    "code": "Visual Studio Code",
    "msedge": "Microsoft Edge",
    "chrome": "Google Chrome",
    "firefox": "Firefox",
    "systemsettings": "Settings",
    "cmd": "Command Prompt",
    "powershell": "PowerShell",
    "pwsh": "PowerShell",
}


def window_pid(hwnd) -> int:
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_title(hwnd) -> str:
    n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def store_app_pid(hwnd, host_pid: int) -> int:
    """Store apps run inside ApplicationFrameHost: the app itself owns a child window."""
    found = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(child, _):
        pid = window_pid(child)
        if pid != host_pid:
            found.append(pid)
            return False
        return True
    ctypes.windll.user32.EnumChildWindows(hwnd, proc(visit), 0)
    return found[0] if found else host_pid


def window_process(hwnd) -> tuple[int, str] | None:
    """(pid, program path) of the program that owns ``hwnd``: for a Store app, the app
    inside its frame window; just the file name when Windows won't say more (an app run as
    administrator). None if it has gone."""
    import psutil

    pid = window_pid(hwnd)
    try:
        proc = psutil.Process(pid)
        if proc.name().lower() == "applicationframehost.exe":
            proc = psutil.Process(store_app_pid(hwnd, pid))
        try:
            return proc.pid, proc.exe()
        except psutil.AccessDenied:
            return proc.pid, proc.name()
    except (psutil.Error, OSError):
        return None


def _cloaked(hwnd) -> bool:
    """Windows hides suspended Store apps and other desktops' windows by "cloaking" them:
    they count as visible but aren't on screen."""
    value = wt.DWORD()
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value),  # DWMWA_CLOAKED
                                                   ctypes.sizeof(value))
    except OSError:
        return False
    return bool(value.value)


_WS_EX_TOOLWINDOW = 0x00000080
_GWL_EXSTYLE = -20


def app_windows() -> list[int]:
    """Windows you can see and switch to, front to back: visible, not minimized, not
    cloaked, titled, not a tool window, not the desktop or the taskbar."""
    if sys.platform != "win32":
        return []
    user32 = ctypes.windll.user32
    user32.GetWindowLongW.restype = ctypes.c_long
    found: list[int] = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)

    def visit(hwnd, _):
        if (user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd)
                and not (user32.GetWindowLongW(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW)
                and window_class(hwnd) not in DESKTOP_CLASSES
                and window_title(hwnd) and not _cloaked(hwnd)):
            found.append(int(hwnd))
        return True
    user32.EnumWindows(proc(visit), 0)  # front to back (z-order)
    return found


def describe_exe(path: str) -> str:
    """The program's own description ("Google Chrome"), or "" if it has none."""
    try:
        import win32api
        lang, codepage = win32api.GetFileVersionInfo(path, "\\VarFileInfo\\Translation")[0]
        value = win32api.GetFileVersionInfo(
            path, f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\FileDescription")
        return str(value or "").strip()
    except Exception:  # noqa: BLE001 - no version info, access denied, pywin32 missing
        return ""


class AppNamer:
    """Program path -> display name, remembered per path (reading version info isn't free)."""

    def __init__(self, overrides: dict[str, str] | None = None,
                 describe: Callable[[str], str] = describe_exe):
        self.overrides = {k.lower(): v for k, v in (overrides or {}).items()}
        self.describe = describe
        self._cache: dict[str, str] = {}

    def name(self, path: str) -> tuple[str, str]:
        """(display name, exe stem). The name is "" for Windows' own surfaces (Start, search)."""
        stem = Path(path).stem.lower()
        if stem in self.overrides:
            return self.overrides[stem], stem
        if stem in SHELL_PROGRAMS:
            return "", stem
        if stem in _NAMES:
            return _NAMES[stem], stem
        if path not in self._cache:
            desc = self.describe(path)
            # A blank description or a file name falls back to the file's own name.
            if not desc or desc.lower().endswith(".exe"):
                desc = Path(path).stem.replace("_", " ").replace(".", " ").strip().title()
            self._cache[path] = desc
        return self._cache[path], stem
