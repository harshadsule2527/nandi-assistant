"""Operate real Chrome windows through Windows UI Automation, without a debug port."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from .base import Tool, ToolResult, function_spec
from .desktop_control import WindowsControls, _same_window
from .fuzzy import normalize
from .registry import strip_fillers, strip_politeness
from .web import pick_profile


@dataclass(frozen=True)
class Tab:
    label: str
    identity: tuple[int, ...]
    selected: bool


@dataclass(frozen=True)
class Observation:
    address: bool = False
    profile: bool = False
    login: bool = False
    repositories: bool = False


def _native(control, hwnd, toolbar=False):
    """A page can render fake tabs and an edit field called 'Address and search bar'."""
    for _ in range(24):
        control = control.GetParentControl()
        if not control or control.ControlType == 50030:  # Document
            return False
        if control.ControlType == 50021:  # ToolBar
            toolbar = False
        if control.NativeWindowHandle == hwnd:  # top-level providers can also expose a pane
            return not toolbar
    return False


def _at(address, url):
    """Match only the requested destination, including e.g. ?tab=repositories."""
    try:
        actual = urlsplit(address if "://" in address else "https://" + address)
        wanted = urlsplit(url)
        return (actual.scheme == wanted.scheme and actual.netloc.lower() == wanted.netloc.lower()
                and actual.path.rstrip("/").casefold() == wanted.path.rstrip("/").casefold()
                and sorted(parse_qsl(actual.query)) == sorted(parse_qsl(wanted.query)))
    except ValueError:
        return False


class ChromeControls(WindowsControls):
    def front(self):
        import win32gui

        hwnd = win32gui.GetForegroundWindow()
        return next((w for w in self.windows() if w.hwnd == hwnd and w.exe == "chrome"), None)

    def _tabs(self, win):
        import uiautomation as auto

        for el, label, _, enabled in self._elements(win.hwnd, (50019,)):  # TabItem
            c = auto.Control.CreateControlFromElement(el)
            if not enabled or not _native(c, win.hwnd):
                continue
            item = c.GetPattern(auto.PatternId.SelectionItemPattern)
            identity = tuple(c.GetRuntimeId() or ())
            if item and identity:
                yield Tab(label, identity, bool(item.IsSelected)), item

    def tabs(self, win):
        return self._call(lambda: [tab for tab, _ in self._tabs(win)])

    def select(self, win, target):
        deadline = time.monotonic() + self.timeout

        def work():
            for tab, item in self._tabs(win):
                if tab == target and _same_window(win) and time.monotonic() < deadline:
                    item.Select()
                    return True
            return False
        return self._call(work)

    def observe(self, win, url, profile):
        """Only return match flags. Never persist browser history or form values."""
        def work():
            import uiautomation as auto

            matched = identified = login = repo_filter = False
            for el, label, kind, enabled in self._elements(win.hwnd, (50004, 50000, 50003)):
                if not enabled:
                    continue
                name = normalize(label)
                if kind == 50000:
                    if not profile or not name:
                        continue
                    p = normalize(profile)
                    if name in {p, "profile " + p, "google account " + p, p + " profile"}:
                        identified |= _native(auto.Control.CreateControlFromElement(el), win.hwnd, toolbar=True)
                elif name in {"find a repository", "search repositories", "find a repository by name"}:
                    repo_filter = True
                elif url and name in {"address and search bar", "address bar", "search or type url"}:
                    c = auto.Control.CreateControlFromElement(el)
                    if c.IsPassword or c.HasKeyboardFocus or not _native(c, win.hwnd, toolbar=True):
                        continue
                    pattern = c.GetPattern(auto.PatternId.ValuePattern)
                    if pattern:
                        address = pattern.Value.strip()
                        matched = _at(address, url) or (
                            url == "https://github.com/login" and _at(address, "https://github.com/"))
                        login = _at(address.split("?")[0], "https://github.com/login")
            return Observation(matched, identified, login, matched and repo_filter)
        return self._call(work)


_ORDINALS = "first second third fourth fifth sixth seventh eighth ninth tenth".split()
_OPEN = r"(?:open|show|go to|switch to|select|bring up|focus|launch) (?:the |my )?"
_ORD = "|".join(_ORDINALS)


class BrowserSessionTool(Tool):
    name = "browser_session"
    answers_directly = True

    def __init__(self, websites, perms, backend=None, wait=4.0):
        self.web = websites
        self.backend = backend or ChromeControls(timeout=3.0)
        self.wait = wait
        self.denied = any(normalize(app) and normalize(app) in "google chrome"
                          for app in perms.denied_apps())

    def match(self, text):
        bare = strip_politeness(strip_fillers(text))
        t = re.sub(r"\bgit hub\b", "github", normalize(bare))
        if re.fullmatch(r"(?:list|show(?: me)?) (?:my |the )?(?:open )?(?:google )?chrome (profiles|tabs)", t):
            return {"action": t.split()[-1]}
        if re.fullmatch(_OPEN + r"(?:existing |already open )?(?:google )?chrome(?: browser| window)?"
                        r"(?: (?:which is |that is |since (?:the )?chrome browser is )?"
                        r"already open(?:ed)?(?: in the background)?)?(?: again)?", t):
            return {"action": "focus" if re.search(r"\b(existing|already|again|switch|focus)\b", t)
                    else "chrome"}
        t = re.sub(r" in (?:google )?chrome$", "", t)
        m = re.fullmatch(_OPEN + rf"(?:chrome (?:(?:with|in) (?:the )?)?)?({_ORD}|\d+)(?: chrome)? (profile|tab)", t)
        if m:
            i = _ORDINALS.index(m[1]) + 1 if m[1] in _ORDINALS else int(m[1][:5])
            return {"action": m[2], "number": i}
        m = re.fullmatch(_OPEN + r"(?:chrome )?profile(?: (?:with (?:the )?name|named|called))? (.+)", t)
        m = m or re.fullmatch(_OPEN + r"(?:chrome (?:in|with) (?:my |the )?)?"
                              r"((?!(?:in|on|using|with)\b)\w+(?: (?!(?:in|on|using|with)\b)\w+){0,2}?)"
                              r" (?:chrome )?profile", t)
        if m and m[1] not in {"github", "linkedin", "facebook", "user", "my"}:
            return {"action": "profile", "spoken": m[1]}
        if re.fullmatch(r"(?:(?:inside|on|in) github (?:i want you to )?)?(?:" + _OPEN +
                        r"|click (?:on )?(?:the )?)?(?:my |the )?(?:github )?(?:repositories|repos)"
                        r"(?: tab| page)?(?: (?:in|on) github)?", t):
            return {"action": "repositories"}
        if re.fullmatch(r"(?:the )?repositories tab (?:is not|isn t) open(?:ed)?(?: yet)?", t):
            return {"action": "check_repositories"}
        if re.fullmatch(r"(?:log ?in|sign ?in|log me in|sign me in)(?: to|to| on)? (?:my )?github"
                        r"(?: account)?(?: in chrome)?", t):
            return {"action": "login", "url": "https://github.com/login"}
        m = re.fullmatch(r"(?:switch to|select|focus|open) (?:the )?(.+?) tab(?: in chrome)?", t)
        if m and m[1] not in {"new", "a new", "another"}:
            return {"action": "tab", "spoken": m[1]}
        # Reuse existing GitHub shortcuts, including project sections and numbered issues.
        site = self.web.match(bare)
        if (site and re.match(r"^https://github\.com(?:/|$)", site["url"], re.I)
                and site["browser"] in (None, "chrome")):
            return {"action": "github", "url": site["url"], "spoken": site["profile"]}
        return None

    def functions(self):
        return [function_spec("control_chrome", "Focus existing Chrome, list or select a Chrome profile or tab, "
                              "or navigate to GitHub or its Repositories page. Login is manual.",
                              {"action": {"type": "string", "enum": [
                                  "focus", "profiles", "profile", "tabs", "tab", "github", "repositories", "login"]},
                               "name": {"type": "string", "description": "Spoken profile or tab name."},
                               "number": {"type": "integer", "description": "One-based profile or tab position."}},
                              ["action"])]

    def args_for(self, function, arguments):
        op = arguments.get("action")
        if op in ("profile", "tab"):
            number = arguments.get("number")
            if type(number) is int and number > 0:
                return {"action": op, "number": number}
            name = arguments.get("name")
            if isinstance(name, str) and 0 < len(name.strip()) <= 80:
                return {"action": op, "spoken": normalize(name)}
        if op in ("login", "github"):
            return {"action": op, "url": "https://github.com/" + ("login" if op == "login" else "")}
        if op in ("profiles", "tabs", "focus", "repositories"):
            return {"action": op}
        return None

    def validate(self, args):
        if self.denied:
            return ToolResult(False, "Chrome is blocked by your application permissions.")
        op = args["action"]
        if op in {"repositories", "check_repositories"}:
            owner = self.web.settings.github_repo.partition("/")[0]
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}", owner):
                return ToolResult(False, "Set web.github_repo to owner/repository so I know whose repositories to open.")
            args["url"] = f"https://github.com/{owner}?tab=repositories"
            args["owner"] = owner
        if "url" in args:
            invalid = self.web.validate({"url": args["url"], "browser": "chrome"})
            if invalid:
                return invalid
        if op in {"tab", "tabs", "profiles", "focus", "check_repositories"}:
            return None
        spoken = args.get("spoken") or ("" if op == "profile" else self.web.settings.profile)
        if op != "profile" and not spoken and not args.get("folder"):
            return None
        profiles = self.web.profiles("chrome")
        if args.get("folder"):
            if profiles.get(args["label"]) != args["folder"]:
                return ToolResult(False, "That Chrome profile changed. Please choose a profile again.")
            return None
        if "number" in args:
            n = args["number"]
            folder = list(profiles.values())[n-1] if 1 <= n <= len(profiles) else None
        else:
            folder = pick_profile(spoken, profiles)
        if not folder:
            choices = ", ".join(profiles) or "none found"
            return ToolResult(False, f"I couldn't match that Chrome profile. Available profiles are {choices}.")
        label = next(label for label, value in profiles.items() if value == folder)
        args.update(folder=folder, label=label, confirm=normalize(label) != normalize(spoken))
        return None

    def confirm_action_for(self, args):
        if args.get("confirm"):
            return "browser_profile"
        if args["action"] in {"profiles", "tabs", "check_repositories"}:
            return None
        return "click" if args["action"] in {"focus", "tab"} else "launch_app"

    def describe(self, args):
        if "label" in args:
            return f"open {'GitHub in ' if 'url' in args else ''}the Chrome profile named {args['label']}"
        return "use Chrome for " + args["action"].replace("_", " ")

    def _tab(self, win, args):
        tabs = self.backend.tabs(win)
        if not tabs:
            return ToolResult(False, "I couldn't read Chrome's tabs.")
        if args["action"] == "tabs":
            return ToolResult(True, "Chrome tabs in this window are " +
                              ", ".join(f"{i}. {tab.label[:70]}" for i, tab in enumerate(tabs[:12], 1)))
        if "number" in args:
            n = args["number"]
            matches = tabs[n-1:n] if n > 0 else []
        else:
            q = args["spoken"]
            matches = [t for t in tabs if normalize(t.label) == q] or [
                t for t in tabs if f" {q} " in f" {normalize(t.label)} "]
        if len(matches) != 1:
            return ToolResult(False, "I couldn't identify a single tab. Say list Chrome tabs, then choose a number.")
        target = matches[0]
        if target.selected or self.backend.select(win, target):
            front = self.backend.front()
            if front and front.hwnd == win.hwnd and any(
                    t.identity == target.identity and t.selected for t in self.backend.tabs(front)):
                return ToolResult(True, f"Chrome is showing the {target.label[:70]} tab.")
        return ToolResult(False, "I couldn't verify that the tab switched.")

    def run(self, args):
        if invalid := self.validate(args):
            return invalid
        try:
            return self._operate(args)
        except Exception:
            return ToolResult(False, "I couldn't inspect or control Chrome. Please bring it to the front and try again.")

    def _operate(self, args):
        op = args["action"]
        if op == "profiles":
            names = self.web.profiles("chrome")
            return ToolResult(bool(names), "Chrome profiles in order are " + ", ".join(names)
                              if names else "I couldn't read any Chrome profiles.")
        if op in {"chrome", "focus", "tabs", "tab"}:
            win = next((w for w in self.backend.windows(include_minimized=True) if w.exe == "chrome"), None)
            if win:
                if not self.backend.switch(win):
                    return ToolResult(False, "Windows didn't bring Chrome to the front.")
                if op in {"tabs", "tab"}:
                    return self._tab(win, args)
                return ToolResult(True, "Chrome is in front.")
            if op != "chrome":
                return ToolResult(False, "I couldn't find an existing Chrome window.")
        url, label = args.get("url", ""), args.get("label", "")
        check = op == "check_repositories"
        if not check:
            exe = self.web.finder("chrome")
            if not exe:
                return ToolResult(False, "I couldn't locate Chrome.")
            self.web.opener(url, "chrome", exe, args.get("folder"))
            args["requested"] = True
        deadline = time.monotonic() + self.wait
        while True:
            win = self.backend.front()
            seen = Observation()
            if win:
                if op == "chrome":
                    return ToolResult(True, "Chrome is in front.")
                seen = self.backend.observe(win, url, label)
                current = self.backend.front()
                if not current or (current.hwnd, current.pid) != (win.hwnd, win.pid):
                    seen = Observation()
                if op == "profile" and seen.profile:
                    return ToolResult(True, f"Chrome is showing the {label} profile.")
                if seen.address and not seen.login:
                    if op == "login":
                        return ToolResult(True, "I see GitHub in Chrome. Please check your account and sign in if needed.")
                    if args.get("owner"):
                        if seen.repositories:
                            return ToolResult(True, f"I see the Repositories page for {args['owner']} in Chrome.")
                    else:
                        return ToolResult(True, "I verified the requested GitHub address in Chrome.")
            if check or time.monotonic() >= deadline:
                if seen.address and args.get("owner"):
                    return ToolResult(False, f"Chrome shows the Repositories address for {args['owner']}, "
                                      "but I couldn't verify the page loaded.")
                if url and seen.login:
                    return ToolResult(False, "GitHub is asking you to sign in. Please finish that in Chrome.")
                if check:
                    return ToolResult(False, "I can't see the Repositories address. Say open GitHub repositories to retry.")
                what = f"the {label} profile" if op == "profile" else "GitHub" if url else "Chrome"
                return ToolResult(False, f"I requested {what}, but couldn't verify it on screen.")
            time.sleep(0.2)
