"""Direct window placement and document scrolling. No keyboard, mouse or clipboard."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import time

from .desktop_click import UiaDesktop


# Exact executable stems only. No matching against document names or window titles.
APPS = {
    "notepad": ("Notepad", "note pad", "Windows Notepad"),
    "calculatorapp": ("Calculator", "Windows Calculator"),
    "mspaint": ("Paint", "Microsoft Paint"),
    "code": ("VS Code", "Visual Studio Code", "vscode"),
    "winword": ("Word", "Microsoft Word"),
    "excel": ("Excel", "Microsoft Excel"),
    "powerpnt": ("PowerPoint", "Microsoft PowerPoint", "power point"),
    "explorer": ("File Explorer", "Windows Explorer", "Explorer"),
}
READERS = {"notepad", "winword"}
Rect = tuple[int, int, int, int]


@dataclass(frozen=True)
class View:
    app: str
    hwnd: int
    identity: tuple
    area: Rect
    position: Rect | float

    @property
    def scrolling(self):
        return isinstance(self.position, float)


class Unavailable(Exception):
    """Only fixed, user-safe messages belong here."""


def _window(app, scrolling):
    import ctypes
    from ctypes import wintypes
    import psutil
    import win32api
    import win32con as con
    import win32gui as gui

    from .. import windows

    matches = []
    for hwnd in windows.app_windows():
        owner = windows.window_process(hwnd)
        if not owner or Path(owner[1]).stem.casefold() != app:
            continue
        cls = windows.window_class(hwnd)
        if app == "explorer" and cls not in {"CabinetWClass", "ExploreWClass"}:
            continue
        if cls == "#32770" or gui.GetWindow(hwnd, con.GW_OWNER):
            continue
        matches.append((hwnd, owner[0], cls))
    if len(matches) != 1:
        raise Unavailable(f"Keep exactly one {APPS[app][0]} window visible and try again.")
    hwnd, pid, cls = matches[0]
    popup = ctypes.windll.user32.GetLastActivePopup
    popup.argtypes = [wintypes.HWND]
    popup.restype = wintypes.HWND
    if (not gui.IsWindowEnabled(hwnd) or ctypes.windll.user32.IsHungAppWindow(hwnd)
            or popup(hwnd) != hwnd):
        raise Unavailable("The window isn't ready. Check for a dialog and try again.")
    mode = gui.GetWindowPlacement(hwnd)[1]
    if not scrolling and (mode != con.SW_SHOWNORMAL or not gui.GetWindowLong(hwnd, con.GWL_STYLE) & con.WS_THICKFRAME):
        raise Unavailable("Use a resizable window in its normal, unmaximized state.")
    monitor = win32api.MonitorFromWindow(hwnd, con.MONITOR_DEFAULTTONULL)
    area = tuple(win32api.GetMonitorInfo(monitor)["Work"])
    title = windows.window_title(hwnd)
    if not title:
        raise Unavailable("The window changed. Please ask again.")
    stamp = (pid, psutil.Process(pid).create_time(), windows.window_pid(hwnd), cls,
             hashlib.sha256(title.encode("utf-8", "surrogatepass")).digest(), mode)
    return View(app, hwnd, stamp, area, tuple(gui.GetWindowRect(hwnd)))


def _place(hwnd, rect):
    import win32con as con
    import win32gui as gui

    left, top, right, bottom = rect
    gui.SetWindowPos(hwnd, 0, left, top, right - left, bottom - top,
                     con.SWP_NOACTIVATE | con.SWP_NOZORDER | con.SWP_NOOWNERZORDER)


def _document(window):
    """Inspect scroll metadata only, never the document's name, value or text."""
    import uiautomation as auto
    from uiautomation.uiautomation import _AutomationClient

    ia = _AutomationClient.instance().IUIAutomation
    root = ia.ElementFromHandle(window.hwnd)
    condition = ia.CreatePropertyCondition(auto.PropertyId.IsScrollPatternAvailableProperty, True)
    items = root.FindAll(4, condition)  # TreeScope_Descendants
    # Legacy Notepad exposes its document as Edit. Never scroll a Word search box.
    types = (50004, 50030) if window.app == "notepad" else (50030,)
    found = []
    for i in range(items.Length if items else 0):
        ctrl = auto.Control.CreateControlFromElement(items.GetElement(i))
        if (ctrl.ControlType not in types or ctrl.IsOffscreen or not ctrl.IsEnabled
                or ctrl.IsPassword or ctrl.ProcessId != window.identity[0]):
            continue
        pattern = ctrl.GetPattern(auto.PatternId.ScrollPattern)
        if not pattern or not pattern.VerticallyScrollable:
            continue
        rid = tuple(ctrl.GetRuntimeId() or ())
        percent = float(pattern.VerticalScrollPercent)
        if rid and 0 <= percent <= 100:
            stamp = (*window.identity, window.position, rid, pattern.VerticalViewSize)
            found.append((View(window.app, window.hwnd, stamp, window.area, percent), pattern))
    if len(found) != 1:
        raise Unavailable("I need one visible document with an accessible vertical scrollbar.")
    return found[0]


class WindowsWorkspace:
    def __init__(self):
        self._uia = UiaDesktop(timeout=4)

    @staticmethod
    def foreground():
        import win32gui
        return win32gui.GetForegroundWindow()

    def read(self, app, scrolling):
        window = _window(app, scrolling)
        if not scrolling:
            return window
        return self._uia._call(lambda: _document(window)[0])

    def apply(self, before, target, stopped):
        # A worker may finish a slow read after its caller timed out. Bound its
        # authority to mutate independently of the worker's wait timeout.
        deadline = time.monotonic() + self._uia.timeout

        def change():
            window = _window(before.app, before.scrolling)
            if before.scrolling:
                current, pattern = _document(window)
                if _window(before.app, True) != window:
                    return False
            else:
                current = window
            if current != before or stopped() or time.monotonic() >= deadline:
                return False
            if before.scrolling:
                pattern.SetScrollPercent(-1.0, target, waitTime=0)
            else:
                _place(before.hwnd, target)
            return True

        if before.scrolling:
            return self._uia._call(change)
        return change()

    def close(self):
        self._uia._worker.close()
