"""Reviewed app commands, scoped to the active window. No general click or key injection."""

from __future__ import annotations

from dataclasses import dataclass
import re
import sys
import threading
import time

from ..redact import has_secret
from .app_controls import CHANGED, TABS, Screen, WindowsAppControls, fingerprint
from .base import ToolResult
from .desktop_windows import APPS, Unavailable
from .document_text import DocumentError
from .permissions import load_permissions


_APPS = {alias.casefold(): app for app in ("notepad", *TABS) for alias in (app, *APPS[app])}
_HELP = ('Keep the target app active. Try "show controls in Notepad", "type Hello in Notepad", '
         '"put draft notes.md in Notepad", \'fill Find with "red" and Replace with "blue" in Notepad\', '
         '"select View tab in Word" or "undo app entry".')
_UNKNOWN = "I couldn't verify that step. Check the app before retrying. I won't repeat it."
_CANDIDATE = re.compile(
    r"\b(?:notepad|note pad|app controls|active app|app entry|app automation|inspect controls|"
    r"show controls|list controls|fields? in|tab in|fill find|focus (?:the )?(?:find|replace))\b"
    r"|\b(?:type|enter) .+? (?:into|in) .+|\bfill .+? (?:field|box) with\b", re.I | re.S)
_SENSITIVE = re.compile(r"\b(?:password|passcode|passphrase|otp|pin|cvv|api key|access token|security code)\b", re.I)
_NOTEPAD = r"(?:windows )?note ?pad"


def app_candidate(text):
    return bool(_CANDIDATE.search(text))


@dataclass(frozen=True)
class Step:
    name: str
    action: str
    text: str = ""


def _request(text):
    t = text.strip().rstrip("!?").strip()
    if re.fullmatch(r"(?:show )?(?:app automation|app controls)(?: help)?[.]?", t, re.I):
        return {"action": "help"}
    if re.fullmatch(r"undo (?:last )?app entry[.]?", t, re.I):
        return {"action": "undo"}
    if re.fullmatch(r"(?:inspect (?:the )?active app|show (?:the )?active app controls)[.]?", t, re.I):
        return {"action": "inspect", "active": True}
    if m := re.fullmatch(r"(?:inspect|show|list) (?:app )?(?:controls|fields) in (.+?)[.]?", t, re.I):
        return {"action": "inspect", "app": _APPS.get(m[1].casefold())}
    if m := re.fullmatch(r"(?:select|switch to) (?:the )?(.+?) tab in (.+?)[.]?", t, re.I):
        app = _APPS.get(m[2].casefold())
        tab = next((n for n in TABS.get(app, ()) if n.casefold() == m[1].casefold()), None)
        if tab:
            return {"action": "navigate", "app": app, "steps": (Step(tab, "select"),)}
        return {"action": "invalid"}
    if m := re.fullmatch(rf"focus (?:the )?(find|replace|document)(?: field)? in {_NOTEPAD}[.]?", t, re.I):
        return {"action": "navigate", "app": "notepad", "steps": (Step(m[1].title(), "focus"),)}
    if m := re.fullmatch(rf"(?:put|insert|type) draft (.+?) (?:in|into) {_NOTEPAD}[.]?", t, re.I):
        key = re.sub(r" dot (txt|md)$", r".\1", m[1], flags=re.I)
        return {"action": "draft", "app": "notepad", "draft": key.casefold()}
    value = r'("[^"\n]+"|[^"\n]+?)'
    if m := re.fullmatch(rf'fill (?:the )?find(?: field)? with {value} and (?:the )?replace'
                         rf'(?: field)? with {value} in {_NOTEPAD}[.]?', t, re.I):
        if any(re.search(r"\band (?:the )?replace(?: field)? with\b", part, re.I)
               for part in m.groups() if not part.startswith('"')):
            return {"action": "invalid"}
        return {"action": "entry", "app": "notepad",
                "steps": (Step("Find", "write", m[1].strip('"')), Step("Replace", "write", m[2].strip('"')))}
    if m := re.fullmatch(rf'fill (?:the )?(find|replace)(?: field)? in {_NOTEPAD} with (.+)', text.strip(), re.I):
        return {"action": "entry", "app": "notepad", "steps": (Step(m[1].title(), "write", m[2]),)}
    m = (re.fullmatch(rf"(?:type|enter) (.+?) (?:into|in) (?:blank )?{_NOTEPAD}[.]?", t, re.I | re.S)
         or re.fullmatch(rf"{_NOTEPAD} mein (.+?) likho[.]?", t, re.I | re.S))
    if m:
        return {"action": "entry", "app": "notepad", "steps": (Step("Document", "write", m[1]),)}
    if re.match(r"(?:fill |focus (?:the )?(?:find|replace|document)|type |enter |insert draft |"
                r"put draft |undo (?:last )?app entry|note ?pad mein )", t, re.I):
        return {"action": "invalid"}
    return None


def _checked_text(step):
    text = step.text
    limit = 4000 if step.name == "Document" else 160
    if (not text.strip() or len(text) > limit or has_secret(text) or _SENSITIVE.search(text)
            or any(not c.isprintable() and not (step.name == "Document" and c in "\n\t") for c in text)):
        raise Unavailable(f"Use up to {limit} characters of plain text without sensitive data.")


def _same_target(before, now, allow_title_change=False):
    left, right = before.window, now.window
    if allow_title_change:
        # Notepad adds an unsaved marker or derives a new tab title after typing.
        if (left.hwnd != right.hwnd or left.app != right.app or left.identity[:4] != right.identity[:4]
                or left.identity[5:] != right.identity[5:] or left.position != right.position or left.area != right.area):
            return False
    elif left != right:
        return False
    return tuple((c.name, c.identity) for c in before.controls) == tuple((c.name, c.identity) for c in now.controls)


class AppWorkflow:
    def __init__(self, config, memory):
        self.config = config
        self.memory = memory
        self.backend = WindowsAppControls() if sys.platform == "win32" else None
        self._lock = threading.RLock()
        self._revision = 0
        self._last = None

    def close(self):
        self._last = None
        if self.backend:
            self.backend.close()

    def match(self, text):
        request = _request(text) if app_candidate(text) else None
        return {"op": "app", **request} if request else None

    def _allowed(self, app):
        if app not in ("notepad", *TABS) or not self.config.get("privacy", "local_only", default=True):
            raise Unavailable("Use Windows Notepad or a supported ribbon in local-only mode.")
        names = (app, *APPS[app])
        for value in load_permissions(self.config).denied_apps():
            key = re.sub("[^a-z0-9]", "", value.lower().removesuffix(".exe"))
            if key and any(key in re.sub("[^a-z0-9]", "", n.lower()) for n in names):
                raise Unavailable("That app is disabled in your permissions.")

    def _prepare(self, args):
        action = args["action"]
        if action == "invalid":
            raise Unavailable(_HELP)
        if action == "help":
            return
        if not self.backend:
            raise Unavailable("App workflows require Windows.")
        if action == "undo":
            if not self._last or self._last[0] != args["session"]:
                raise Unavailable("No verified app entry to undo in this session.")
            _, saved, names = self._last
            args["app"] = saved.window.app
            args["steps"] = tuple(Step(n, "write") for n in reversed(names))
        if args.get("active"):
            args["app"] = self.backend.current_app()
        app = args["app"]
        self._allowed(app)
        if action == "inspect":
            return
        if args.setdefault("revision", self._revision) != self._revision:
            raise Unavailable(CHANGED)
        if action == "draft":
            if args.get("meeting"):
                from .meeting_prep import check_calendar
                check_calendar(self.config, args["meeting"])
            if sources := args.get("summary_sources"):
                sources.check(self.memory, args["session"], self.config.resolve_path("data/documents"))
            row = self.memory.draft(args["session"], args["draft"]) if self.memory else None
            if not row or args.setdefault("draft_id", row["id"]) != row["id"]:
                raise Unavailable("The draft is missing or changed. Review it again in this session.")
            args["version"] = row["version"]
            args["steps"] = (Step("Document", "write", row["body"]),)
        steps = args["steps"]
        for step in steps:
            if step.action == "write" and action != "undo":
                _checked_text(step)
        names = tuple(s.name for s in steps)
        screen = self.backend.read(app, names, names if action == "undo" else ())
        if args.setdefault("before", screen) != screen:
            raise Unavailable(CHANGED)
        if action == "undo":
            if not _same_target(saved, screen) or any(screen.get(n).value != saved.get(n).value for n in names):
                raise Unavailable("The entry changed. I won't clear it.")
        for step in steps:
            field = screen.get(step.name)
            if action != "undo" and step.action == "write" and field.value:
                raise Unavailable(f"The {step.name} control already has text. Choose an empty one.")
            if (step.action == "select" and field.selected) or (step.action == "focus" and field.focused):
                raise Unavailable("Already selected or focused.")

    def validate(self, args):
        try:
            with self._lock:
                self._prepare(args)
        except (Unavailable, DocumentError) as exc:
            return ToolResult(False, str(exc))
        except Exception:
            return ToolResult(False, "I couldn't verify the requested app. No action taken.")

    def describe(self, args):
        app, steps = APPS[args["app"]][0], args["steps"]
        if args["action"] == "undo":
            return "clear only my unchanged entry in " + " and ".join(s.name for s in steps) + f" in {app}"
        if args["action"] == "navigate":
            step = steps[0]
            return f"{step.action} {step.name} in {app}"
        if steps[0].name == "Document":
            source = f'version {args["version"]} of "{args["draft"]}"' if "draft" in args else "this text"
            if args.get("summary_sources"):
                return (f"put the reviewed {source} in the empty Notepad document? "
                        "Notepad may retain unsaved text. Proceed without saving a file")
            return (f'put {source} into the empty Notepad document? Notepad may retain unsaved text.\n'
                    f'{steps[0].text}\nProceed without saving')
        fields = " then ".join(f'fill {s.name} with "{s.text}"' for s in steps)
        return f"{fields} in Notepad, leaving the form open without running a replacement"

    def _verify(self, before, step, verify):
        names = tuple(c.name for c in before.controls)
        for delay in (0, 0.05, 0.12):
            if delay:
                time.sleep(delay)
            now = self.backend.read(before.window.app, names, verify)
            if not _same_target(before, now, step.name == "Document" and step.action == "write"):
                break
            if any(c.value != now.get(c.name).value for c in before.controls if c.name != step.name):
                break
            field = now.get(step.name)
            if ((step.action == "focus" and field.focused) or (step.action == "select" and field.selected)
                    or (step.action == "write" and field.value == fingerprint(step.text))):
                return now
            if field.value != before.get(step.name).value:
                break
        raise Unavailable(_UNKNOWN)

    def run(self, args, cancelled):
        with self._lock:
            if problem := self.validate(args):
                return problem
            if args["action"] == "help":
                return ToolResult(True, _HELP)
            if args["action"] == "inspect":
                try:
                    screen = self.backend.read(args["app"])
                    labels = [c.name + (" (selected)" if c.selected else " (focused)" if c.focused else "")
                              for c in screen.controls]
                    if not labels:
                        raise Unavailable(CHANGED)
                    return ToolResult(True, "Available controls in " + APPS[args["app"]][0] + ". " + ", ".join(labels))
                except Exception:
                    return ToolResult(False, "No supported controls verified. Keep one requested window in front.")
            before = args["before"]
            undo = args["action"] == "undo"
            written = [s.name for s in args["steps"]] if undo else []
            completed = []
            try:
                for step in args["steps"]:
                    self._allowed(args["app"])
                    if cancelled() or not self.backend.apply(before, step, tuple(written), cancelled):
                        raise Unavailable(CHANGED)
                    self._revision += 1
                    if step.action == "write":
                        if undo:
                            written.remove(step.name)
                        else:
                            written.append(step.name)
                    before = self._verify(before, step, tuple(written))
                    completed.append(step.name)
                    if step.action == "write":
                        saved = Screen(before.window, tuple(c for c in before.controls if c.name in written))
                        self._last = (args["session"], saved, tuple(written)) if written else None
            except Exception:
                if completed:
                    return ToolResult(False, "Verified " + ", ".join(completed) + ". I stopped before verifying "
                                      'the rest. Check the app. Say "undo app entry" to review the verified part.')
                return ToolResult(False, _UNKNOWN, {"unverified": True})
            if undo:
                return ToolResult(True, "Cleared and verified my app entry.")
            if args["action"] == "navigate":
                return ToolResult(True, f"Verified {completed[0]} in {APPS[args['app']][0]}.")
            effect = "Nandi didn't save the document." if "Document" in completed else "No replacement was run."
            return ToolResult(True, "Verified " + " and ".join(completed) + f'. {effect} Say "undo app entry" to clear it.')
