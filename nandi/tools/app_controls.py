"""Windows controls for reviewed app workflows. UIA objects stay on the COM worker."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import time

from .desktop_click import UiaDesktop
from .desktop_windows import Unavailable, View, _window


TABS = {
    "winword": ("Home", "Insert", "Layout", "References", "Review", "View"),
    "excel": ("Home", "Insert", "Page Layout", "Formulas", "Data", "Review", "View"),
    "powerpnt": ("Home", "Insert", "Design", "Transitions", "Animations", "Review", "View"),
    "mspaint": ("Home", "View"),
}
CLASSES = {"notepad": "notepad", "winword": "opusapp", "excel": "xlmain",
           "powerpnt": "pptframeclass", "mspaint": "mspaintapp"}
_FIELDS = {"find": "Find", "find what": "Find", "find text": "Find",
           "replace": "Replace", "replace with": "Replace", "replace text": "Replace"}
CHANGED = "The app or its controls changed. Please review again."


def fingerprint(text):
    if not text:
        return b""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(normalized.encode("utf-8")).digest()


@dataclass(frozen=True)
class Control:
    name: str
    identity: tuple
    value: bytes = b""
    selected: bool = False
    focused: bool = False


@dataclass(frozen=True)
class Screen:
    window: View
    controls: tuple[Control, ...]

    def get(self, name):
        matches = [c for c in self.controls if c.name == name]
        if len(matches) != 1:
            raise Unavailable(f'I need one visible, editable or selectable "{name}" control.')
        return matches[0]


def _trusted_notepad(exe):
    """Do not type into an arbitrary executable that happens to be named Notepad."""
    path = Path(exe)
    if not path.is_absolute() or ".." in path.parts or str(path).startswith("\\\\"):
        return False
    system = Path(os.environ["SystemRoot"])
    if any(path == base / "notepad.exe" for base in (system, system / "System32", system / "SysWOW64")):
        return True
    apps = Path(os.environ["ProgramFiles"]) / "WindowsApps"
    package = path.parent.parent.name.casefold()
    return (path.parent.parent.parent == apps and path.parent.name.casefold() == "notepad"
            and path.name.casefold() == "notepad.exe" and package.startswith("microsoft.windowsnotepad_")
            and package.endswith("__8wekyb3d8bbwe"))


def _active(app):
    import win32gui as gui
    from .. import windows

    hwnd = gui.GetForegroundWindow()
    owner = windows.window_process(hwnd) if hwnd else None
    if not owner or Path(owner[1]).stem.casefold() != app:
        raise Unavailable("Bring the requested app to the front and keep it active during review.")
    if app == "notepad" and not _trusted_notepad(owner[1]):
        raise Unavailable("I couldn't verify Windows Notepad.")
    window = _window(app, True)
    if (window.hwnd != hwnd or window.identity[0] != owner[0]
            or window.identity[3].casefold() != CLASSES[app] or gui.GetForegroundWindow() != hwnd):
        raise Unavailable(CHANGED)
    return window


def _message(hwnd, message, wparam=0, buf=None):
    """Bound native edit calls, including the readback. Never retry a timed-out write."""
    from ctypes import wintypes as wt

    send = ctypes.windll.user32.SendMessageTimeoutW
    send.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                     ctypes.POINTER(ctypes.c_size_t))
    send.restype = wt.LPARAM
    result = ctypes.c_size_t()
    if not send(hwnd, message, wparam, ctypes.addressof(buf) if buf is not None else 0,
                0x0002 | 0x0020, 900, ctypes.byref(result)):
        raise TimeoutError()
    return result.value


def _document_handle(window, ctrl):
    import win32con as con
    import win32gui as gui
    from .. import windows

    hwnd = ctrl.NativeWindowHandle
    if (not hwnd or not gui.IsChild(window.hwnd, hwnd) or windows.window_pid(hwnd) != window.identity[0]
            or windows.window_class(hwnd).lower() not in {"edit", "richeditd2dpt", "richedit50w"}
            or not gui.IsWindowEnabled(hwnd) or not gui.IsWindowVisible(hwnd)):
        return None
    style = gui.GetWindowLong(hwnd, con.GWL_STYLE)
    if style & con.ES_MULTILINE and not style & (con.ES_PASSWORD | con.ES_READONLY):
        return hwnd
    return None


def _document_state(hwnd, verify):
    import win32con as con

    length = _message(hwnd, con.WM_GETTEXTLENGTH)
    if length == 0:
        return b""
    if not verify or length > 8000:
        return b"occupied"
    buf = ctypes.create_unicode_buffer(length + 1)
    count = _message(hwnd, con.WM_GETTEXT, length + 1, buf)
    if count != length or length != _message(hwnd, con.WM_GETTEXTLENGTH):
        raise Unavailable(CHANGED)
    return fingerprint(buf.value)


def _write_document(hwnd, text):
    import win32con as con

    # EM_REPLACESEL on an empty editor leaves a normal native undo record.
    buf = ctypes.create_unicode_buffer(text.replace("\n", "\r\n"))
    _message(hwnd, con.EM_REPLACESEL if text else con.WM_SETTEXT, int(bool(text)), buf)


def _controls(window, names, verify):
    """Read only the supported roles. Do not request the name or text of a document."""
    import uiautomation as auto
    from uiautomation.uiautomation import _AutomationClient

    ia = _AutomationClient.instance().IUIAutomation
    root = ia.ElementFromHandle(window.hwnd)
    types = (50004, 50030) if window.app == "notepad" else (50019,)
    conditions = [ia.CreatePropertyCondition(auto.PropertyId.ControlTypeProperty, t) for t in types]
    condition = conditions[0] if len(types) == 1 else ia.CreateOrConditionFromArray(conditions)
    items = root.FindAll(4, condition)
    found = []
    if items and items.Length > 100:
        raise Unavailable("Too many controls. Close other panels and try again.")
    for i in range(items.Length if items else 0):
        ctrl = auto.Control.CreateControlFromElement(items.GetElement(i))
        if (ctrl.ControlType not in types or ctrl.IsOffscreen or not ctrl.IsEnabled
                or ctrl.ProcessId != window.identity[0] or ctrl.IsPassword):
            continue
        rid = tuple(ctrl.GetRuntimeId() or ())
        if not rid:
            continue
        if window.app != "notepad":
            label = (ctrl.Name or "").strip()
            if label not in TABS[window.app] or (names and label not in names):
                continue
            pattern = ctrl.GetPattern(auto.PatternId.SelectionItemPattern)
            if pattern:
                found.append((Control(label, rid, selected=bool(pattern.IsSelected)), ctrl, pattern))
            continue
        hwnd = _document_handle(window, ctrl)
        if hwnd:
            if not names or "Document" in names:
                value = _document_state(hwnd, "Document" in verify) if names else b""
                found.append((Control("Document", (rid, hwnd), value, focused=bool(ctrl.HasKeyboardFocus)),
                              ctrl, hwnd))
            continue
        if ctrl.ControlType != 50004 or not ctrl.IsKeyboardFocusable:
            continue
        label = _FIELDS.get((ctrl.Name or "").strip().rstrip(":").casefold())
        if not label or (names and label not in names):
            continue
        pattern = ctrl.GetPattern(auto.PatternId.ValuePattern)
        if pattern and not pattern.IsReadOnly:
            current = pattern.Value if names else ""
            if not isinstance(current, str):
                continue
            value = fingerprint(current) if label in verify else (b"occupied" if current else b"")
            found.append((Control(label, rid, value, focused=bool(ctrl.HasKeyboardFocus)), ctrl, pattern))
    if names:
        found.sort(key=lambda row: row[0].name)
    return found


def _capture(app, names, verify):
    window = _active(app)
    found = _controls(window, names, verify)
    if _active(app) != window:
        raise Unavailable(CHANGED)
    screen = Screen(window, tuple(row[0] for row in found))
    for name in names:
        screen.get(name)
    return screen, found


class WindowsAppControls:
    def __init__(self):
        self.uia = UiaDesktop(timeout=4)

    @staticmethod
    def current_app():
        import win32gui as gui
        from .. import windows

        hwnd = gui.GetForegroundWindow()
        owner = windows.window_process(hwnd) if hwnd else None
        return Path(owner[1]).stem.casefold() if owner else None

    def read(self, app, names=(), verify=()):
        return self.uia._call(lambda: _capture(app, names, verify)[0])

    def apply(self, before, step, verify, stopped):
        deadline = time.monotonic() + self.uia.timeout

        def change():
            names = tuple(c.name for c in before.controls)
            current, found = _capture(before.window.app, names, verify)
            if current != before:
                return False
            _, ctrl, pattern = next(row for row in found if row[0].name == step.name)
            if step.action == "write":
                if step.name == "Document":
                    if _document_state(pattern, True) != before.get(step.name).value:
                        return False
                elif fingerprint(pattern.Value) != before.get(step.name).value:
                    return False
            if stopped() or time.monotonic() >= deadline or _active(before.window.app) != before.window:
                return False
            if stopped() or time.monotonic() >= deadline:
                return False
            if step.action == "select":
                pattern.Select(waitTime=0)
            elif step.action == "focus":
                ctrl.SetFocus()
            elif step.name == "Document":
                _write_document(pattern, step.text)
            else:
                pattern.SetValue(step.text, waitTime=0)
            return True

        return self.uia._call(change)

    def close(self):
        self.uia._worker.close()
