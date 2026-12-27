"""Desktop clicks: "click Save", "click the Downloads link in Chrome", "what can I click?".

Finds buttons, links, tabs, menu items, list items and checkboxes by their label through
Windows UI Automation (the accessibility tree screen readers use; the ``uiautomation``
library), in the window in front or in a named app's window, and acts on them through the
control's own action (Invoke, Toggle, Select, Expand), so the mouse pointer isn't moved.
Only a control with no such action gets a real mouse click.

Understands, on the fast path:
    "click save" / "click on the Downloads link" / "tap the OK button"
    "click Sign in in Chrome" / "press the Save button in Notepad"
    "what can I click" / "what buttons are there in Chrome"
and, through the model, ``click_in_app(target, app)`` and ``list_buttons(app)``.

Safety:
* A click on anything that sounds like it deletes, sends, buys, installs, signs out, agrees
  or confirms ("Delete", "Send", "Place order", "OK", "Yes", "Allow", ...) always asks
  "Should I ...?" first (action ``click_risky``, which ``[confirmation]`` can't turn off;
  add ``"click"`` to ``require_for`` to confirm every click). What it asks about is the
  control it actually found, not what you said: "click the red one" that turns out to be
  "Delete" asks.
* If the window changed between the question and your "yes" (that control is gone or
  another took its place), nothing is clicked.
* Never in password managers, Windows' sign-in and permission prompts, or apps in
  ``[apps] deny`` (config/permissions.toml).
* With no app named, Nandi's own window (the terminal you type to it in) is skipped: the
  click goes to the app you were using.

Some apps don't show Windows what's in them (WhatsApp, Claude and other web-view apps often
expose only unnamed panes): Nandi says so instead of guessing where to click.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
import time
from dataclasses import dataclass
from typing import Callable

from ..logging_setup import get_logger
from .base import Tool, ToolResult, function_spec
from .com_worker import ReplaceableWorker
from .fuzzy import normalize, score

log = get_logger("nandi.tools.desktop_click")

INSTALL_HINT = 'Desktop clicks need the uiautomation package: uv pip install -e ".[system]"'
CALL_TIMEOUT = 15.0
_CHANGED = "That window changed since I asked, so I didn't click anything."

# Labels that delete, send, spend, install, sign out, agree or confirm: always ask first.
_RISKY = re.compile(
    r"\b(?:delete|remove|erase|discard|trash|bin|clear|reset|format|wipe|purge|destroy"
    r"|uninstall|install|update|upgrade|restart|reboot|shut\s*down|power\s*off|sign\s*out|log\s*out"
    r"|send|submit|post|publish|share|reply|forward|upload|tweet|comment"
    r"|merge|commit|push|deploy|fork|archive|invite|revoke|release|create|close|reopen"
    r"|resolve|enable|disable|run workflow|squash|rebase|discard|save changes|make public"
    r"|buy|purchase|pay|checkout|check\s*out|order|subscribe|unsubscribe|donate|transfer|withdraw"
    r"|confirm|accept|agree|allow|approve|grant|authori[sz]e|continue|proceed|apply|ok|okay|yes"
    r"|block|report|end\s*task|kill|terminate|close\s*account|deactivate|overwrite|replace"
    r"|don'?t\s*save|do\s*not\s*save|move\s*to|empty|permanently|unfriend|unfollow|leave)\b",
    re.IGNORECASE,
)
# Never clicked in (or screenshot-read in): password managers, Windows credential / sign-in prompts.
SENSITIVE_APPS = frozenset({
    "keepass", "keepassxc", "1password", "bitwarden", "lastpass", "dashlane",
    "nordpass", "roboform", "enpass", "credentialuibroker", "consent", "logonui",
    "lockapp", "credwiz",
})
_NEVER = set(SENSITIVE_APPS)

# UI Automation control types Nandi will click, in order of preference for a tie.
_KINDS = {50000: "button", 50031: "button", 50005: "link", 50011: "menu item",
          50019: "tab", 50007: "list item", 50024: "tree item", 50002: "checkbox",
          50013: "option", 50003: "drop-down"}
_KIND_ORDER = ["button", "link", "menu item", "tab", "checkbox", "option", "list item",
               "tree item", "drop-down"]
_KIND_WORDS = r"button|link|tab|option|menu(?:\s+item)?|item|icon|checkbox|check\s*box|box|drop-?down"

_ALIASES = {"vs code": "code", "vscode": "code", "edge": "msedge", "terminal": "windowsterminal",
            "file explorer": "explorer", "explorer": "explorer", "files": "explorer",
            "settings": "systemsettings", "calculator": "calculatorapp", "word": "winword",
            "powerpoint": "powerpnt"}


@dataclass(frozen=True)
class Clickable:
    name: str
    kind: str        # "button", "link", ...
    enabled: bool
    nth: int         # which of the controls with this name and kind (to find it again)


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    app: str         # display name: "Google Chrome"
    exe: str         # program file stem: "chrome"
    pid: int


# -- Windows backend ------------------------------------------------------------------------

class UiaDesktop:
    """Windows and their controls through UI Automation, on a replaceable worker thread
    (UI Automation objects belong to the thread that made them)."""

    def __init__(self, timeout: float = CALL_TIMEOUT):
        self.timeout = timeout
        self._worker = ReplaceableWorker(
            prefix="nandi-uia",
            initializer=self._init_thread,
            timeout=timeout,
            preflight=self._check_uia,
        )
        from ..windows import AppNamer
        self._namer = AppNamer()

    @staticmethod
    def _check_uia() -> None:
        import uiautomation  # noqa: F401 - fail on caller thread with ImportError

    @staticmethod
    def _init_thread() -> None:
        import uiautomation as auto
        auto.InitializeUIAutomationInCurrentThread()

    def _call(self, fn: Callable, *args):
        return self._worker.call(fn, *args)

    def windows(self, *, include_minimized: bool = False) -> list[Window]:
        """Windows you can see, front to back."""
        from ..windows import app_windows, window_process, window_title
        out = []
        for hwnd in app_windows(include_minimized=include_minimized):
            owner = window_process(hwnd)
            if owner is None:
                continue
            app, exe = self._namer.name(owner[1])
            if app:
                out.append(Window(hwnd, window_title(hwnd), app, exe, owner[0]))
        return out

    @staticmethod
    def _elements(hwnd: int, types=_KINDS):
        """(element, name, type id, enabled) for visible controls of the requested types."""
        import uiautomation as auto
        from uiautomation.uiautomation import _AutomationClient

        ia = _AutomationClient.instance().IUIAutomation
        cache = ia.CreateCacheRequest()
        for pid in (auto.PropertyId.NameProperty, auto.PropertyId.ControlTypeProperty,
                    auto.PropertyId.IsEnabledProperty, auto.PropertyId.IsOffscreenProperty):
            cache.AddProperty(pid)
        conditions = [ia.CreatePropertyCondition(auto.PropertyId.ControlTypeProperty, t) for t in types]
        kinds = conditions[0] if len(conditions) == 1 else ia.CreateOrConditionFromArray(conditions)
        root = ia.ElementFromHandle(hwnd)
        # One cross-process call with the properties cached: ~3x faster than walking the tree
        # (a full Chrome window: 0.15 s).
        found = root.FindAllBuildCache(4, kinds, cache)  # 4 = TreeScope_Descendants
        out = []
        for i in range(found.Length if found else 0):
            el = found.GetElement(i)
            name = (el.CachedName or "").strip()
            if (name or el.CachedControlType == 50004) and not el.CachedIsOffscreen:
                out.append((el, name, el.CachedControlType, bool(el.CachedIsEnabled)))
        return out

    def controls(self, hwnd: int) -> list[Clickable]:
        def work():
            seen: dict[tuple[str, str], int] = {}
            out = []
            for _, name, type_id, enabled in self._elements(hwnd):
                kind = _KINDS[type_id]
                nth = seen.get((name, kind), 0)
                seen[(name, kind)] = nth + 1
                out.append(Clickable(name[:120], kind, enabled, nth))
            return out
        return self._call(work)

    def act(self, hwnd: int, target: Clickable) -> str:
        """Click ``target`` (found again by name, kind and position). Returns how."""
        def work():
            import uiautomation as auto

            nth = 0
            for el, name, type_id, enabled in self._elements(hwnd):
                if name[:120] == target.name and _KINDS[type_id] == target.kind:
                    if nth == target.nth:
                        if not enabled:
                            raise LookupError(target.name)
                        return self._activate(auto.Control.CreateControlFromElement(el), hwnd)
                    nth += 1
            raise LookupError(target.name)
        return self._call(work)

    @staticmethod
    def _activate(ctrl, hwnd: int) -> str:
        import uiautomation as auto

        P = auto.PatternId
        pattern = ctrl.GetPattern(P.InvokePattern)
        if pattern is not None:
            pattern.Invoke()
            return "invoke"
        pattern = ctrl.GetPattern(P.TogglePattern)
        if pattern is not None:
            pattern.Toggle()
            return "toggle"
        pattern = ctrl.GetPattern(P.SelectionItemPattern)
        if pattern is not None:
            pattern.Select()
            return "select"
        pattern = ctrl.GetPattern(P.ExpandCollapsePattern)
        if pattern is not None:
            if pattern.ExpandCollapseState == auto.ExpandCollapseState.Expanded:
                pattern.Collapse()
            else:
                pattern.Expand()
            return "expand"
        # No action of its own: a real click in its middle (the window must be in front).
        import ctypes
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        if ctypes.windll.user32.GetForegroundWindow() != hwnd:
            raise LookupError("window is no longer in front")
        ctrl.Click(simulateMove=False)
        return "mouse"


# -- parsing --------------------------------------------------------------------------------

_APP_TAIL = r"(?:\s+(?:in|on)\s+(?:the\s+|my\s+)?(?P<app>[\w .+'&-]{2,40}?)(?:\s+(?:app|window))?)?"
_VERB = (r"(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?")
_CLICK = re.compile(_VERB + r"(?:click|tap)\s+(?:on\s+)?(?:the\s+)?(?P<rest>.+?)"
                    r"(?:\s+for\s+me)?(?:\s+please)?", re.IGNORECASE)
_PRESS = re.compile(_VERB + r"press\s+(?:on\s+)?(?:the\s+)?(?P<rest>.+?\s+button(?:\s+(?:in|on)\s+.+?)?)"
                    r"(?:\s+for\s+me)?(?:\s+please)?", re.IGNORECASE)
_SPLIT = re.compile(r"\s+(?:in|on)(?=\s)", re.IGNORECASE)  # lookahead: "in on" splits twice
_KIND_TAIL = re.compile(r"\s+(?:" + _KIND_WORDS + r")$", re.IGNORECASE)


def _split_app(rest: str) -> tuple[str, str | None]:
    """"sign in on chrome" -> ("sign in", "chrome"): the app follows the LAST "in" / "on"."""
    cuts = list(_SPLIT.finditer(rest))
    if cuts:
        last = cuts[-1]
        app = re.sub(r"^\s*(?:the|my)\s+|\s+(?:app|window)$", "", rest[last.end():], flags=re.I).strip()
        target = rest[:last.start()].strip()
        if target and app and len(app) <= 40 and len(app.split()) <= 4:
            return target, app
    return rest.strip(), None


_LIST = [re.compile(rx + _APP_TAIL, re.IGNORECASE) for rx in (
    r"(?:what|which)\s+(?:can\s+i|could\s+i|can\s+you)\s+click(?:\s+on)?(?:\s+here)?",
    r"what(?:'s|\s+is)\s+clickable(?:\s+here)?",
    r"(?:what|which)\s+buttons\s+(?:are\s+there|can\s+i\s+(?:click|press)|do\s+you\s+see)",
    r"(?:list|show\s+me|read\s+out)\s+(?:the|all\s+the)\s+buttons",
)]


def _clean_app(app: str | None) -> str | None:
    app = (app or "").strip()
    if not app or app.lower() in {"this", "here", "it", "the screen", "screen", "this window",
                                  "window", "front"}:
        return None
    return app


def parse(text: str) -> dict | None:
    t = re.sub(r"\s+", " ", text.replace("’", "'")).strip().rstrip("?.!").strip()
    for rx in _LIST:
        m = rx.fullmatch(t)
        if m:
            return {"action": "list", "target": "", "app": _clean_app(m.group("app")), "said": ""}
    for rx in (_CLICK, _PRESS):
        m = rx.fullmatch(t)
        if not m:
            continue
        rest = _KIND_TAIL.sub("", m.group("rest").strip()).strip()  # "the log in button"
        target, app = _split_app(rest)
        target = _KIND_TAIL.sub("", target).strip().strip("'\"“”")
        if not target or len(target) > 80:
            return None
        # "click sign in" has no app; "click log in on chrome" does. When the app part names
        # no open window, the whole phrase is tried as the label (``said``).
        return {"action": "click", "target": target, "app": _clean_app(app),
                "said": _KIND_TAIL.sub("", rest).strip()}
    return None


# -- matching -------------------------------------------------------------------------------

def _label(text: str) -> str:
    t = normalize(text)
    return re.sub(r"\s+(?:" + _KIND_WORDS + r")$", "", t).strip() or t


def best_match(spoken: str, controls: list[Clickable]) -> Clickable | None:
    """The control ``spoken`` names: an exact label first, then one that starts with it or
    contains it as whole words (the shortest), then a close spelling."""
    want = _label(spoken)
    if not want:
        return None

    def rank(c: Clickable):
        return (not c.enabled, _KIND_ORDER.index(c.kind), len(c.name))

    exact = [c for c in controls if _label(c.name) == want or normalize(c.name) == want]
    if exact:
        return min(exact, key=rank)
    pad = f" {want} "
    words = [c for c in controls if pad in f" {normalize(c.name)} "]
    if words:
        return min(words, key=lambda c: (normalize(c.name).find(want) != 0,) + rank(c))
    scored = [(score(want, normalize(c.name)), c) for c in controls if len(c.name) <= 60]
    scored = [(s, c) for s, c in scored if s >= 85]
    if scored:
        return max(scored, key=lambda sc: (sc[0], -_KIND_ORDER.index(sc[1].kind)))[1]
    return None


def _quote(name: str) -> str:
    return f'"{name}"'


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _own_pids() -> set[int]:
    """This process and the ones that started it (the terminal you type to Nandi in)."""
    try:
        import psutil
        me = psutil.Process(os.getpid())
        return {me.pid, *(p.pid for p in me.parents())}
    except Exception:  # noqa: BLE001
        return {os.getpid()}


# -- the tool -------------------------------------------------------------------------------

class DesktopClickTool(Tool):
    name = "desktop_click"
    description = "Click buttons, links and tabs in open app windows."
    confirm_action = "click"

    def __init__(self, perms=None, backend=None, own_pids: set[int] | None = None):
        self.perms = perms
        self.backend = backend if backend is not None else UiaDesktop()
        self._own = own_pids if own_pids is not None else _own_pids()
        deny = [normalize(n) for n in (perms.denied_apps() if perms is not None else [])]
        self._deny = set(deny) | _NEVER

    def match(self, text: str) -> dict | None:
        return parse(text)

    def functions(self) -> list[dict]:
        return [
            function_spec(
                "click_in_app",
                "Click a button, link, tab or menu item by its label in an open app window "
                "(the one in front unless app is given).",
                {"target": {"type": "string", "description": "The label, e.g. Save, Downloads, Sign in."},
                 "app": {"type": "string", "description": "App whose window to click in, e.g. Chrome. "
                         "Leave out for the window in front."}},
                ["target"]),
            function_spec(
                "list_buttons",
                "List the buttons and links that can be clicked in an open app window.",
                {"app": {"type": "string", "description": "App to look in. Leave out for the window in front."}}),
        ]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        app = _clean_app(str(arguments.get("app") or ""))
        if function == "list_buttons":
            return {"action": "list", "target": "", "app": app, "said": ""}
        if function == "click_in_app":
            target = str(arguments.get("target") or "").strip()
            if not target or len(target) > 80:
                return None
            return {"action": "click", "target": target, "app": app, "said": target}
        return None

    # -- which window ----------------------------------------------------------------------
    def _window(self, app: str | None, *, include_minimized: bool = False) -> Window | None:
        wins = (self.backend.windows(include_minimized=True)
                if include_minimized and isinstance(self.backend, UiaDesktop) else self.backend.windows())
        if not app:
            return next((w for w in wins if w.pid not in self._own), None)
        key = normalize(app)
        alias = _ALIASES.get(key)
        best, best_score = None, 0.0
        for w in wins:  # front to back: the first of equals wins
            if alias and w.exe == alias:
                return w
            s = max(score(key, normalize(w.app)), score(key, w.exe))
            if s > best_score:
                best, best_score = w, s
        if best_score >= 80:
            return best
        return next((w for w in wins if f" {key} " in f" {normalize(w.title)} "), None)

    def _blocked(self, win: Window) -> bool:
        names = {normalize(win.app), win.exe}
        return bool(names & self._deny) or any(d and d in n for d in self._deny for n in names)

    def _resolve(self, args: dict) -> tuple[Window | None, list[Clickable] | None, ToolResult | None]:
        if sys.platform != "win32" and isinstance(self.backend, UiaDesktop):
            return None, None, ToolResult(False, "Clicking in apps only works on Windows.")
        try:
            win = self._window(args.get("app"))
            if win is None and args.get("app") and args.get("action") == "click" \
                    and args.get("said") and args["said"] != args.get("target"):
                # "click turn on in place" with no app called "place": maybe the whole phrase
                # is the label, in the window in front. Only if that window has it.
                front = self._window(None)
                if front is not None and not self._blocked(front):
                    labels = self.backend.controls(front.hwnd)
                    if best_match(args["said"], labels) is not None:
                        args.update(target=args["said"], app=None)
                        return front, labels, None
            if win is None:
                where = f"an open {args['app']} window" if args.get("app") else "a window to click in"
                return None, None, ToolResult(False, f"I can't see {where}. It may be minimized.")
            if self._blocked(win):
                return win, None, ToolResult(False, f"I don't click in {win.app}: it's on my never list.")
            controls = self.backend.controls(win.hwnd)
        except ImportError:
            return None, None, ToolResult(False, INSTALL_HINT)
        except TimeoutError:
            return None, None, ToolResult(False, "That window didn't answer in time.")
        except Exception as exc:  # noqa: BLE001 - COMError / window vanished mid-walk
            log.warning("desktop_click inspect failed: %s", exc)
            return None, None, ToolResult(False, f"I couldn't inspect that window ({exc}).")
        if not controls:
            return win, None, ToolResult(False, f"{win.app} doesn't show Windows its buttons, so I "
                                                "can't click in it.")
        return win, controls, None

    def validate(self, args: dict) -> ToolResult | None:
        if args.get("action") != "click":
            return None
        win, controls, problem = self._resolve(args)
        if problem is not None:
            return problem
        hit = best_match(args["target"], controls)
        if hit is None and args.get("said") and args["said"] != args["target"]:
            hit = best_match(args["said"], controls)
        before = args.get("found")
        if before is not None and (hit is None or not hit.enabled):
            return ToolResult(False, _CHANGED)  # asked about it, and now it's gone or greyed out
        if hit is None:
            seen = [c.name for c in controls if c.enabled and len(c.name) <= 40]
            names = list(dict.fromkeys(seen))[:8]
            tail = f" I can see {_join([_quote(n) for n in names])}." if names else ""
            return ToolResult(False, f"I couldn't find {_quote(args['target'])} in {win.app}.{tail}")
        if not hit.enabled:
            return ToolResult(False, f"{_quote(hit.name)} in {win.app} is greyed out right now.")
        found = {"name": hit.name, "kind": hit.kind, "nth": hit.nth, "hwnd": win.hwnd,
                 "app": win.app, "pid": win.pid, "page": hashlib.sha256(win.title.encode()).hexdigest()}
        if before is not None and before != found:
            return ToolResult(False, _CHANGED)
        args["found"] = found
        return None

    def confirm_action_for(self, args: dict) -> str | None:
        if args.get("action") != "click":
            return None
        found = args.get("found") or {}
        if _RISKY.search(found.get("name") or "") or _RISKY.search(args.get("target") or ""):
            return "click_risky"
        return "click"

    def describe(self, args: dict) -> str:
        found = args.get("found")
        if args.get("action") == "list":
            return "list what I can click"
        if found:
            return f"click {_quote(found['name'])} in {found['app']}"
        return f"click {_quote(args.get('target', ''))}"

    def run(self, args: dict) -> ToolResult:
        if args.get("action") == "list":
            return self._list(args)
        if "found" not in args:
            problem = self.validate(args)
            if problem is not None:
                return problem
        f = args["found"]
        try:
            how = self.backend.act(f["hwnd"], Clickable(f["name"], f["kind"], True, f["nth"]))
        except LookupError:
            return ToolResult(False, f"{_quote(f['name'])} is gone from {f['app']}, so I didn't click it.")
        except TimeoutError:
            return ToolResult(False, f"{f['app']} didn't answer in time; it may not have clicked.")
        except Exception as exc:  # noqa: BLE001 - COMError / target closed mid-click
            log.warning("desktop_click act failed: %s", exc)
            return ToolResult(False, f"Couldn't click {_quote(f['name'])} in {f['app']}: {exc}")
        verb = {"toggle": "Toggled", "select": "Selected", "expand": "Opened"}.get(how, "Clicked")
        return ToolResult(True, f"{verb} {_quote(f['name'])} in {f['app']}.", {"how": how, **f})

    def _list(self, args: dict) -> ToolResult:
        win, controls, problem = self._resolve(args)
        if problem is not None:
            return problem
        usable = [c for c in controls if c.enabled and len(c.name) <= 40]
        usable.sort(key=lambda c: _KIND_ORDER.index(c.kind))  # buttons first, stable otherwise
        names = list(dict.fromkeys(c.name for c in usable))
        shown = names[:15]
        more = f", and {len(names) - len(shown)} more" if len(names) > len(shown) else ""
        if not shown:
            return ToolResult(True, f"I can't see anything to click in {win.app} right now.")
        return ToolResult(True, f"In {win.app} I can click {_join([_quote(n) for n in shown])}{more}.",
                          {"app": win.app, "names": names})

