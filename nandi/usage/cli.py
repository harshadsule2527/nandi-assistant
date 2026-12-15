"""``python -m nandi usage``: your app usage in a terminal.

    python -m nandi usage                    # today, every app
    python -m nandi usage yesterday          # any period the voice understands
    python -m nandi usage last 7 days --app chrome
    python -m nandi usage --clear            # delete everything recorded (asks first)
"""

from __future__ import annotations

from ..tools.app_usage import AppUsageTool, say_duration
from .periods import parse_period
from .tracker import UsageSettings, UsageStore


def _bar(seconds: float, most: float, width: int = 24) -> str:
    return "#" * max(1, round(width * seconds / most)) if most else ""


def run_usage(config, period_words: list[str], app: str | None = None, clear: bool = False,
              yes: bool = False) -> int:
    path = UsageSettings.db_path(config)
    if clear:
        if not path.exists():
            print("Nothing recorded yet.")
            return 0
        if not yes and input(f"Delete all app usage recorded in {path}? This can't be "
                             "undone. [y/N] ").strip().lower() not in ("y", "yes"):
            print("Kept.")
            return 0
        store = UsageStore(path)
        n = store.clear()
        store.close()
        print(f"Deleted {n} rows of app usage.")
        return 0

    period = parse_period(" ".join(period_words))
    if period is None:
        print(f"I don't know the period {' '.join(period_words)!r}. Try: today, yesterday, "
              "this week, last week, this month, last 7 days, monday, 2026-12-14.")
        return 2
    settings = UsageSettings.from_config(config)
    if not path.exists():
        print("Nothing recorded yet." + ("" if settings.enabled else
                                         " Tracking is off ([usage] enabled = false)."))
        return 0
    store = UsageStore(path)
    try:
        tool = AppUsageTool(store, enabled=True)
        if app:
            print(tool.run({"app": app, "period": " ".join(period_words) or "today"}).message)
            return 0
        totals = [(a, s) for a, _, s in store.totals(period.first, period.last) if s >= 30]
        total = sum(s for _, s in totals)
        days = "" if period.first == period.last else f" ({period.first} to {period.last})"
        print(f"App usage {period.label}{days}: {say_duration(total)} in all")
        if not settings.enabled:
            print("(tracking is off now: [usage] enabled = false)")
        most = totals[0][1] if totals else 0
        width = max((len(a) for a, _ in totals), default=0)
        for name, secs in totals:
            print(f"  {name:<{width}}  {say_duration(secs):>20}  {_bar(secs, most)}")
        if not totals:
            print("  nothing recorded")
        return 0
    finally:
        store.close()
