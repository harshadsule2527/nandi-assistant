"""Reviewed local desktop changes with readback and one guarded in-memory undo."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
import sys
import threading
import time

from .base import Tool, ToolResult
from .app_workflow import AppWorkflow, app_candidate
from .desktop_windows import APPS, READERS, Unavailable, View, WindowsWorkspace

_ALIASES = {name.casefold(): app for app, names in APPS.items() for name in names}
_CHANGED = "The desktop changed. I stopped. Review the windows and ask again."
_HELP = ('Try "arrange Notepad and Calculator side by side", "snap Paint left", '
         '"scroll Notepad to 50 percent" or "undo desktop change".')
_UNVERIFIED = "I couldn't verify the desktop change. Check the windows before trying again."
_SCROLL = r"(?:the )?(top|bottom|middle|\d{1,3}\s*(?:%|percent))"


def desktop_candidate(text):
    return app_candidate(text) or bool(re.search(
        r"\b(?:snap|desktop|side by side|scroll|window layout)\b", " ".join(text.split()), re.I))


def _key(name):
    return re.sub(r"[^a-z0-9]", "", name.lower().removesuffix(".exe"))


def _half(area, right):
    x, y, end, bottom = area
    mid = (x + end) // 2
    return (mid, y, end, bottom) if right else (x, y, mid, bottom)


def _matches(actual, wanted):
    if wanted.scrolling and actual.scrolling:
        return (replace(actual, position=wanted.position) == wanted
                and abs(actual.position - wanted.position) <= 1.0)
    return actual == wanted


@dataclass(frozen=True)
class Change:
    before: View
    after: View

    def inverse(self):
        return Change(self.after, self.before)


class DesktopWorkspaceTool(Tool):
    name = "desktop_workspace"
    description = "Arrange open windows or scroll a document after review."
    answers_directly = True

    def __init__(self, permissions, backend=None, *, config=None, memory=None):
        self.permissions = permissions
        self.workflow = AppWorkflow(config, memory) if config is not None else None
        self.backend = backend if backend is not None else (WindowsWorkspace() if sys.platform == "win32" else None)
        self._lock = threading.Lock()
        self._last = None
        self._revision = 0

    def close(self):
        if self.workflow:
            self.workflow.close()
        if self.backend:
            self.backend.close()
        self._last = None

    def match(self, text):
        if self.workflow and (request := self.workflow.match(text)):
            return request
        t = " ".join(text.lower().split()).rstrip(" .!?")
        if t in {"show desktop controls", "desktop controls", "what desktop controls are available",
                 "desktop controls dikhao"}:
            return {"op": "help"}
        if re.fullmatch(r"(?:undo|revert) (?:my |the )?(?:last )?(?:desktop change|window layout)|desktop undo karo", t):
            return {"op": "undo"}
        if m := (re.fullmatch(r"(?:arrange|put|show|place|tile) (.+?) and (.+?) side by side", t)
                 or re.fullmatch(r"(.+?) aur (.+?)(?: ko)? side by side (?:rakho|lagao)", t)):
            return {"op": "pair", "apps": [m[1], m[2]]}
        if m := re.fullmatch(r"snap (.+?) (?:to )?(?:the )?(left|right)(?: half)?", t):
            return {"op": "snap", "apps": [m[1]], "right": m[2] == "right"}
        m = re.fullmatch(rf"scroll (.+?) to {_SCROLL}", t)
        reverse = re.fullmatch(rf"scroll to {_SCROLL} in (.+)", t)
        if m or reverse:
            app, pos = (m[1], m[2]) if m else (reverse[2], reverse[1])
            percent = (int(re.match(r"\d+", pos)[0]) if pos[0].isdigit()
                       else {"top": 0, "middle": 50, "bottom": 100}[pos])
            return {"op": "scroll", "apps": [app], "percent": percent}
        if re.match(r"(?:snap |(?:arrange|put|show|place|tile) .*side by side\b|scroll .*?\bto\b|"
                    r"(?:undo|revert) (?:my |the )?(?:last )?(?:desktop change|window layout))", t):
            return {"op": "invalid"}
        return None

    def confirm_action_for(self, args):
        if args["op"] == "app":
            return None if args["action"] in {"help", "inspect", "invalid"} else "workspace_change"
        return "workspace_change" if args["op"] not in {"help", "invalid"} else None

    def _allowed(self, app):
        names = [_key(name) for name in (app, *APPS[app])]
        denied = [_key(n) for n in self.permissions.denied_apps()]
        return not any(d and d in n for d in denied for n in names)

    def _read(self, view):
        return self.backend.read(view.app, view.scrolling)

    def _prepare(self, args):
        op = args["op"]
        if op == "undo":
            if not self._last or self._last[0] != args["session"]:
                raise Unavailable("No verified desktop change to undo in this session.")
            changes = tuple(c.inverse() for c in reversed(self._last[1]))
            if any(not self._allowed(c.before.app) or self._read(c.before) != c.before for c in changes):
                raise Unavailable(_CHANGED)
            return changes
        apps = [_ALIASES.get(name) for name in args["apps"]]
        if None in apps or len(set(apps)) != len(apps) or not all(self._allowed(app) for app in apps):
            raise Unavailable('Choose distinct supported apps. Say "show desktop controls" for the list.')
        if op == "scroll" and (apps[0] not in READERS or not 0 <= args["percent"] <= 100):
            raise Unavailable("Choose Notepad or Word and a position from 0 to 100 percent.")
        views = [self.backend.read(app, op == "scroll") for app in apps]
        if len({v.area for v in views}) != 1 or len({v.hwnd for v in views}) != len(views):
            raise Unavailable("Use two different windows on the same monitor.")
        changes = []
        for index, view in enumerate(views):
            target = (float(args["percent"]) if op == "scroll"
                      else _half(view.area, args.get("right", index == 1)))
            changes.append(Change(view, replace(view, position=target)))
        return tuple(changes)

    def validate(self, args):
        if args["op"] == "app":
            return self.workflow.validate(args)
        if args["op"] == "invalid":
            return ToolResult(False, _HELP)
        if args["op"] == "help":
            return None
        if not self.backend:
            return ToolResult(False, "These desktop controls need Windows.")
        try:
            with self._lock:
                foreground = self.backend.foreground()
                if not foreground:
                    return ToolResult(False, _CHANGED)
                changes = self._prepare(args)
                if (args.setdefault("revision", self._revision) != self._revision
                        or args.setdefault("foreground", foreground) != foreground
                        or args.setdefault("changes", changes) != changes
                        or foreground != self.backend.foreground()):
                    return ToolResult(False, _CHANGED)
                if all(_matches(c.before, c.after) for c in changes):
                    return ToolResult(True, "Already in that position.")
        except Unavailable as exc:
            return ToolResult(False, str(exc))
        except Exception:
            return ToolResult(False, "I couldn't inspect the requested windows. No change made.")
        return None

    def describe(self, args):
        if args["op"] == "app":
            return self.workflow.describe(args)
        names = [APPS[c.before.app][0] for c in args["changes"]]
        if args["op"] == "undo":
            return "restore the previous " + ("scroll position in " if args["changes"][0].before.scrolling
                                              else "window positions for ") + " and ".join(names)
        if args["op"] == "scroll":
            return f'scroll {names[0]} to {args["percent"]} percent'
        if args["op"] == "pair":
            return f"move and resize {names[0]} on the left and {names[1]} on the right of their monitor"
        return f'move and resize {names[0]} to the {"right" if args["right"] else "left"} half of its monitor'

    def _verify(self, change):
        # Wait briefly for Windows to publish the new position. Never replay a write.
        for delay in (0, 0.05, 0.1):
            if delay:
                time.sleep(delay)
            current = self._read(change.after)
            if _matches(current, change.after):
                return Change(change.before, current)
            if current != change.before:
                break
        raise Unavailable(_UNVERIFIED)

    def _rollback(self, attempted):
        restored = True
        for change in reversed(attempted):
            try:
                current = self._read(change.before)
                if current == change.before:
                    continue
                if current != change.after:
                    restored = False
                    continue  # Never overwrite an intervening manual adjustment.
                back = change.inverse()
                if not self.backend.apply(back.before, back.after.position, lambda: False):
                    restored = False
                    continue
                self._verify(back)
            except Exception:
                restored = False
        return restored

    def run(self, args, *, cancelled=lambda: False):
        if args["op"] == "app":
            return self.workflow.run(args, cancelled)
        if args["op"] == "help":
            apps = ", ".join(names[0] for app, names in APPS.items() if self._allowed(app))
            return ToolResult(True, f"Window layouts support {apps or 'no allowed apps'}. "
                              "Document scrolling requires a supported Notepad or Word scrollbar. " + _HELP)
        with self._lock:
            if args["revision"] != self._revision:
                return ToolResult(False, _CHANGED)
            attempted = []

            def stopped():
                return cancelled() or self.backend.foreground() != args["foreground"]

            try:
                for change in args["changes"]:
                    if stopped() or self._read(change.before) != change.before:
                        raise Unavailable(_CHANGED)
                    if _matches(change.before, change.after):
                        continue
                    attempted.append(change)
                    if not self.backend.apply(change.before, change.after.position, stopped):
                        attempted.pop()  # No write was issued. Never undo a user's concurrent move.
                        raise Unavailable(_CHANGED)
                    attempted[-1] = self._verify(change)
                expected = {c.before.app: c.before for c in args["changes"]}
                expected.update({c.after.app: c.after for c in attempted})
                if any(self._read(view) != view for view in expected.values()) or stopped():
                    raise Unavailable(_CHANGED)
            except TimeoutError:
                # A timed-out UI Automation write might still be returning. Never repeat it.
                return ToolResult(False, _UNVERIFIED)
            except Exception:
                if not attempted:
                    return ToolResult(False, _CHANGED)
                if not self._rollback(attempted):
                    return ToolResult(False, _UNVERIFIED)
                return ToolResult(False, "Stopped. I verified the original positions.")
            self._revision += 1
            if args["op"] == "undo":
                self._last = None
                return ToolResult(True, "Restored and verified the previous positions.")
            self._last = (args["session"], tuple(attempted))
            return ToolResult(True, 'Position verified. Say "undo desktop change" to restore it.')
