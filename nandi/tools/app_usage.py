"""App usage: "what apps did I use today?", "how long was I on Chrome yesterday?".

Answers from what ``nandi.usage.tracker`` recorded (app names and time only, on this PC).
Understands, on the fast path:
    "what apps did I use today" / "my screen time this week" / "show my app usage"
    "how long did I use chrome today" / "how much time did I spend on whatsapp yesterday"
    "how long have I been on the computer today" / "which app did I use the most last week"
and, through the model, ``app_usage(app, period)``. Periods: today (the default),
yesterday, the day before yesterday, this / last week, this / last month, the last N days,
a weekday ("on Monday"), or a date.

Websites aren't apps: time on YouTube is time in the browser, and Nandi says so.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Callable

from ..usage.periods import PERIOD_RE, Period, parse_period
from ..usage.tracker import UsageStore
from .base import Tool, ToolResult, function_spec
from .fuzzy import normalize, score

# Spoken names that don't look like the app's own ("vs code" is "Visual Studio Code").
_ALIASES = {"vs code": "code", "vscode": "code", "visual studio code": "code",
            "edge": "msedge", "terminal": "windowsterminal", "file explorer": "explorer",
            "explorer": "explorer", "files": "explorer", "word": "winword",
            "excel": "excel", "powerpoint": "powerpnt", "outlook": "outlook",
            "teams": "ms-teams", "settings": "systemsettings"}
_PC = re.compile(r"(?:the\s+|my\s+|this\s+)?(?:pc|computer|laptop|system|screen|machine)", re.I)

_OVERVIEW = re.compile(
    r"(?:what|which)\s+apps?\s+(?:did|have)\s+i\s+(?:used?|been\s+using|been\s+on|spen[dt]\s+(?:my\s+)?time\s+(?:on|in))"
    r"|(?:what(?:'s|\s+is|\s+was)\s+)?my\s+(?:screen|pc|computer|app)\s+(?:time|usage)"
    r"|(?:show|tell|give)\s+me\s+my\s+(?:app|screen|pc|computer)\s+(?:usage|time)"
    r"|(?:show\s+(?:me\s+)?)?(?:my\s+)?app\s+usage"
    r"|what\s+(?:did|have)\s+i\s+(?:do|been\s+doing)\s+on\s+(?:the\s+|my\s+)?(?:pc|computer|laptop)",
    re.IGNORECASE,
)
_TOP = re.compile(
    r"(?:which|what)\s+app\s+(?:did|have)\s+i\s+(?:used?|been\s+using|spen[dt]\s+(?:the\s+)?most\s+time\s+(?:on|in))"
    r"(?:\s+(?:the\s+)?most)?"
    r"|(?:what(?:'s|\s+is|\s+was)\s+)?my\s+most\s+used\s+app",
    re.IGNORECASE,
)
_ONE_APP = re.compile(
    r"how\s+(?:long|much\s+time|much)\s+(?:did|have|was|were)\s+i\s+(?:been\s+)?"
    r"(?:spen[dt]\s+(?:on|in|using)|(?:been\s+)?(?:using|on|in)|used?|spen[dt]\s+time\s+(?:on|in|using))"
    r"\s+(?P<app>.+)",
    re.IGNORECASE,
)


def parse(text: str) -> dict | None:
    """``{"app": str | None, "period": str, "top": bool}`` for a usage question, else None."""
    t = re.sub(r"\s+", " ", text.replace("’", "'")).strip().rstrip("?.!").strip()
    period = ""
    m = PERIOD_RE.search(t)
    if m and m.start() > 0:
        period, t = m.group("period"), t[:m.start()].strip().rstrip(",")
    if parse_period(period) is None:
        return None
    if _TOP.fullmatch(t):
        return {"app": None, "period": period or "today", "top": True}
    if _OVERVIEW.fullmatch(t):
        return {"app": None, "period": period or "today", "top": False}
    m = _ONE_APP.fullmatch(t)
    if m:
        app = re.sub(r"^(?:the\s+)", "", m.group("app").strip(), flags=re.I)
        app = re.sub(r"\s+app$", "", app, flags=re.I).strip()
        if not app or len(app) > 40:
            return None
        if _PC.fullmatch(app):
            app = None   # "how long have I been on the computer": all of it
        return {"app": app, "period": period or "today", "top": False}
    return None


def say_duration(seconds: float) -> str:
    """Spoken length: "2 hours 10 minutes", "35 minutes", "under a minute"."""
    minutes = int(round(seconds / 60))
    if minutes < 1:
        return "under a minute"
    h, m = divmod(minutes, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    return " ".join(parts)


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


class AppUsageTool(Tool):
    name = "app_usage"
    description = "How long the user used each app on this PC."
    confirm_action = None

    def __init__(self, store: UsageStore | None, enabled: bool = True,
                 today: Callable[[], dt.date] = dt.date.today, top_n: int = 3):
        self.store = store
        self.enabled = enabled
        self.today = today
        self.top_n = top_n

    def match(self, text: str) -> dict | None:
        return parse(text)

    def functions(self) -> list[dict]:
        return [function_spec(
            "app_usage",
            "How long the user used apps on this PC (screen time), from Nandi's own local record.",
            {"app": {"type": "string", "description": "One app to ask about, e.g. Chrome. Leave "
                     "out for all apps."},
             "period": {"type": "string", "description": "today (default), yesterday, this week, "
                        "last week, this month, last 7 days, or a weekday like monday."}},
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        if function != "app_usage":
            return None
        app = str(arguments.get("app") or "").strip() or None
        if app and _PC.fullmatch(app):
            app = None
        period = str(arguments.get("period") or "today").strip()
        if parse_period(period, self.today()) is None:
            period = "today"
        return {"app": app, "period": period, "top": False}

    def describe(self, args: dict) -> str:
        return f"check your app usage ({args.get('period') or 'today'})"

    # answering -------------------------------------------------------------------------------
    def _resolve(self, spoken: str) -> str | None:
        """The recorded app the user means, or None."""
        known = self.store.known_apps()
        key = normalize(spoken)
        alias = _ALIASES.get(key)
        best, best_score = None, 0.0
        for app, exe in known:
            if alias and exe == alias:
                return app
            s = max(score(key, normalize(app)), score(key, normalize(exe)))
            if s > best_score:
                best, best_score = app, s
        return best if best_score >= 75 else None

    def run(self, args: dict) -> ToolResult:
        if not self.enabled or self.store is None:
            return ToolResult(False, "I'm not keeping track of app usage: it's off in my "
                                     "settings ([usage] enabled in config/nandi.toml).")
        period = parse_period(args.get("period"), self.today()) or parse_period("", self.today())
        totals = self.store.totals(period.first, period.last)
        since = self._since(period)
        if args.get("app"):
            return self._one(args["app"], period, totals, since)
        if not totals:
            return ToolResult(True, f"I have no app usage for {self._when(period)}.{since or self._only_while()}",
                              {"total_s": 0})
        total = sum(s for _, _, s in totals)
        if args.get("top"):
            app, _, secs = totals[0]
            verb = "You've used" if period.is_today else "You used"
            return ToolResult(True, f"{verb} {app} the most {period.label}: {say_duration(secs)}.{since}",
                              {"app": app, "seconds": round(secs)})
        top = [f"{app} ({say_duration(secs)})" for app, _, secs in totals[: self.top_n] if secs >= 60]
        verb = "you've been on the PC for" if period.is_today else "you were on the PC for"
        lead = f"{period.label[0].upper()}{period.label[1:]} {verb} {say_duration(total)}"
        msg = f"{lead}, mostly {_join(top)}." if top else f"{lead}."
        return ToolResult(True, msg + since, {"total_s": round(total),
                                              "apps": [(a, round(s)) for a, _, s in totals]})

    def _one(self, spoken: str, period: Period, totals, since: str) -> ToolResult:
        app = self._resolve(spoken)
        secs = next((s for a, _, s in totals if a == app), 0.0) if app else 0.0
        if not app or secs < 30:
            who = app or spoken
            return ToolResult(True, f"I haven't seen you use {who} {period.label}. I only count apps, "
                                    "not the websites inside a browser." + since,
                              {"app": app, "seconds": 0})
        verb = "You've used" if period.is_today else "You used"
        return ToolResult(True, f"{verb} {app} for {say_duration(secs)} {period.label}.{since}",
                          {"app": app, "seconds": round(secs)})

    def _since(self, period: Period) -> str:
        """A note when the period starts before Nandi began counting."""
        first = self.store.first_day()
        if first is None or first <= period.first:
            return ""
        return f" I started counting on {first:%A %d %B}.".replace(" 0", " ")

    @staticmethod
    def _when(period: Period) -> str:
        return period.label.removeprefix("on ").removeprefix("in ")

    @staticmethod
    def _only_while() -> str:
        return " I only count while Nandi is running."
