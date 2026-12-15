"""App usage: periods, the sampler, the store, the tool and the CLI."""

from __future__ import annotations

import datetime as dt

import pytest

from nandi.tools.app_usage import AppUsageTool, parse, say_duration
from nandi.usage.periods import parse_period
from nandi.usage.tracker import (AppNamer, Foreground, UsageSettings, UsageStore, UsageTracker,
                                 schedule_usage)

TODAY = dt.date(2026, 12, 15)  # a Tuesday


# -- periods --------------------------------------------------------------------------------

@pytest.mark.parametrize("text,first,last,label", [
    ("", TODAY, TODAY, "today"),
    ("so far today", TODAY, TODAY, "today"),
    ("yesterday", dt.date(2026, 12, 14), dt.date(2026, 12, 14), "yesterday"),
    ("the day before yesterday", dt.date(2026, 12, 13), dt.date(2026, 12, 13), "the day before yesterday"),
    ("this week", dt.date(2026, 12, 14), TODAY, "this week"),
    ("last week", dt.date(2026, 12, 7), dt.date(2026, 12, 13), "last week"),
    ("the past week", dt.date(2026, 12, 9), TODAY, "in the last 7 days"),
    ("this month", dt.date(2026, 12, 1), TODAY, "this month"),
    ("last month", dt.date(2026, 11, 1), dt.date(2026, 11, 30), "last month"),
    ("in the last 3 days", dt.date(2026, 12, 13), TODAY, "in the last 3 days"),
    ("on monday", dt.date(2026, 12, 14), dt.date(2026, 12, 14), "on Monday"),
    ("tuesday", TODAY, TODAY, "today"),
    ("last tuesday", dt.date(2026, 12, 8), dt.date(2026, 12, 8), "on Tuesday"),
    ("2026-12-01", dt.date(2026, 12, 1), dt.date(2026, 12, 1), "on Tuesday 1 December"),
])
def test_periods(text, first, last, label):
    p = parse_period(text, TODAY)
    assert (p.first, p.last, p.label) == (first, last, label)


def test_unknown_period_is_none():
    assert parse_period("next year", TODAY) is None


# -- parsing requests ----------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("what apps did I use today", {"app": None, "period": "today", "top": False}),
    ("What's my screen time this week?", {"app": None, "period": "this week", "top": False}),
    ("show my app usage", {"app": None, "period": "today", "top": False}),
    ("how long did I use chrome today", {"app": "chrome", "period": "today", "top": False}),
    ("how much time did I spend on WhatsApp yesterday", {"app": "WhatsApp", "period": "yesterday", "top": False}),
    ("how long have I been on the computer today", {"app": None, "period": "today", "top": False}),
    ("which app did I use the most last week", {"app": None, "period": "last week", "top": True}),
    ("how long did I spend in vs code on monday", {"app": "vs code", "period": "on monday", "top": False}),
    ("how long have I been using the spotify app", {"app": "spotify", "period": "today", "top": False}),
])
def test_parse(text, expected):
    assert parse(text) == expected


@pytest.mark.parametrize("text", [
    "how long is the movie", "how long did it take", "what apps can you open",
    "how long until my reminder", "what's on my screen", "open chrome",
])
def test_not_usage(text):
    assert parse(text) is None


@pytest.mark.parametrize("secs,said", [
    (10, "under a minute"), (60, "1 minute"), (35 * 60, "35 minutes"),
    (3600, "1 hour"), (2 * 3600 + 10 * 60, "2 hours 10 minutes"),
])
def test_say_duration(secs, said):
    assert say_duration(secs) == said


# -- sampler -------------------------------------------------------------------------------

class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def store(tmp_path):
    s = UsageStore(tmp_path / "usage.db")
    yield s
    s.close()


def _tracker(store, front, idle=0.0, playing=False, **settings):
    clock = Clock(dt.datetime(2026, 12, 15, 10, 0, 0).timestamp())
    t = UsageTracker(store, UsageSettings(**settings), front=lambda: front[0],
                     idle=lambda: idle, playing=lambda: playing, clock=clock)
    return t, clock


CHROME = Foreground("Google Chrome", "chrome")
CODE = Foreground("Visual Studio Code", "code")


def test_counts_time_between_looks(store):
    front = [CHROME]
    t, clock = _tracker(store, front)
    assert t.sample() is None            # the first look only starts the clock
    for _ in range(12):
        clock.t += 5
        t.sample()
    front[0] = CODE
    clock.t += 5
    t.sample()
    totals = {a: s for a, _, s in store.totals(TODAY, TODAY)}
    assert totals == {"Google Chrome": 60.0, "Visual Studio Code": 5.0}


def test_gap_counts_nothing(store):
    t, clock = _tracker(store, [CHROME])
    t.sample()
    clock.t += 3600                      # asleep, or another Nandi had the job
    assert t.sample() is None
    clock.t += 5
    assert t.sample() == CHROME
    assert store.totals(TODAY, TODAY)[0][2] == 5.0


def test_idle_stops_counting_unless_media_plays(store):
    t, clock = _tracker(store, [CHROME], idle=600)
    t.sample(); clock.t += 5
    assert t.sample() is None
    t2, clock2 = _tracker(store, [CHROME], idle=600, playing=True)
    t2.sample(); clock2.t += 5
    assert t2.sample() == CHROME
    t3, clock3 = _tracker(store, [CHROME], idle=600, playing=True, count_media_when_idle=False)
    t3.sample(); clock3.t += 5
    assert t3.sample() is None


def test_nothing_in_front_and_ignored_apps(store):
    t, clock = _tracker(store, [None])
    t.sample(); clock.t += 5
    assert t.sample() is None
    t2, clock2 = _tracker(store, [CHROME], ignore=["chrome"])
    t2.sample(); clock2.t += 5
    assert t2.sample() is None
    assert store.totals(TODAY, TODAY) == []


def test_pause_forgets_the_last_look(store):
    t, clock = _tracker(store, [CHROME])
    t.sample(); clock.t += 5
    t.pause()
    assert t.sample() is None


def test_namer_uses_description_overrides_and_skips_the_shell():
    namer = AppNamer({"agy": "Antigravity"}, describe=lambda p: "Kiro" if "kiro" in p.lower() else "")
    assert namer.name(r"C:\Apps\Kiro.exe") == ("Kiro", "kiro")
    assert namer.name(r"C:\Apps\agy.exe") == ("Antigravity", "agy")
    assert namer.name(r"C:\Windows\explorer.exe") == ("File Explorer", "explorer")
    assert namer.name(r"C:\Windows\SystemApps\SearchHost.exe")[0] == ""
    assert namer.name(r"C:\Tools\my_tool.exe") == ("My Tool", "my_tool")   # no description


def test_store_prunes_old_days_and_clears(store):
    store.add(dt.datetime(2026, 1, 1, 9), "Old", "old", 60)
    store.add(dt.datetime(2026, 12, 15, 9), "New", "new", 60)
    assert store.prune(90, today=TODAY) == 1
    assert [a for a, _ in store.known_apps()] == ["New"]
    assert store.clear() == 1


# -- the tool -------------------------------------------------------------------------------

def _filled(store):
    for hour, app, exe, secs in [(9, "Google Chrome", "chrome", 5400), (10, "Visual Studio Code", "code", 3000),
                                 (11, "WhatsApp", "whatsapp", 900), (12, "Notepad", "notepad", 20)]:
        store.add(dt.datetime(2026, 12, 15, hour), app, exe, secs)
    store.add(dt.datetime(2026, 12, 14, 20), "Google Chrome", "chrome", 1800)
    return AppUsageTool(store, today=lambda: TODAY)


def test_overview_today(store):
    r = _filled(store).run({"app": None, "period": "today"})
    assert r.ok
    assert r.message == ("Today you've been on the PC for 2 hours 35 minutes, mostly Google Chrome "
                         "(1 hour 30 minutes), Visual Studio Code (50 minutes) and WhatsApp (15 minutes).")


def test_one_app_fuzzy_and_alias(store):
    tool = _filled(store)
    assert tool.run({"app": "chrome", "period": "yesterday"}).message == \
        "You used Google Chrome for 30 minutes yesterday."
    assert "Visual Studio Code for 50 minutes today" in tool.run({"app": "vs code", "period": "today"}).message
    assert "WhatsApp for 15 minutes" in tool.run({"app": "whats app", "period": ""}).message


def test_unknown_app_mentions_websites(store):
    r = _filled(store).run({"app": "youtube", "period": "today"})
    assert "haven't seen you use youtube today" in r.message and "websites" in r.message


def test_most_used(store):
    assert _filled(store).run({"app": None, "period": "today", "top": True}).message.startswith(
        "You've used Google Chrome the most today: 1 hour 30 minutes.")


def test_says_when_counting_started(store):
    r = _filled(store).run({"app": None, "period": "last week"})
    assert "no app usage for last week" in r.message and "I started counting on Monday 14 December" in r.message


def test_off_says_so():
    r = AppUsageTool(None, enabled=False).run({"app": None, "period": "today"})
    assert not r.ok and "off" in r.message


def test_model_arguments():
    tool = AppUsageTool(None, today=lambda: TODAY)
    assert tool.args_for("app_usage", {"app": "Chrome", "period": "yesterday"}) == \
        {"app": "Chrome", "period": "yesterday", "top": False}
    assert tool.args_for("app_usage", {"app": "the computer", "period": "someday"}) == \
        {"app": None, "period": "today", "top": False}
    assert tool.args_for("other", {}) is None


# -- wiring ---------------------------------------------------------------------------------

class FakeSched:
    def __init__(self):
        self.jobs = {}

    def every(self, name, secs, fn, first_in=None):
        self.jobs[name] = fn

    def cron(self, name, expr, fn):
        self.jobs[name] = fn

    def once(self, name, delay, fn):
        self.jobs[name] = fn


class Cfg:
    def __init__(self, tmp_path, usage):
        self.tmp, self.usage = tmp_path, usage

    def get(self, *keys, default=None):
        return self.usage if keys == ("usage",) else default

    def resolve_path(self, p):
        return self.tmp / p


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows sampler")
def test_scheduled_only_in_the_owning_process(tmp_path):
    sched = FakeSched()
    owner = {"held": False}
    guard = lambda fn: (lambda: fn() if owner["held"] else None)  # noqa: E731
    tracker = schedule_usage(Cfg(tmp_path, {"interval_secs": 5}), sched, guard)
    assert set(sched.jobs) == {"app-usage", "app-usage-prune", "app-usage-prune-startup"}
    tracker._last = 1.0
    sched.jobs["app-usage"]()            # not the owner: pauses, counts nothing
    assert tracker._last is None
    tracker.store.close()
    assert schedule_usage(Cfg(tmp_path, {"enabled": False}), FakeSched(), guard) is None


def test_cli_lists_and_clears(tmp_path, capsys, monkeypatch):
    from nandi.usage.cli import run_usage
    cfg = Cfg(tmp_path, {})
    s = UsageStore(UsageSettings.db_path(cfg))
    s.add(dt.datetime.now(), "Google Chrome", "chrome", 3600)
    s.close()
    assert run_usage(cfg, []) == 0
    out = capsys.readouterr().out
    assert "App usage today: 1 hour in all" in out and "Google Chrome" in out
    assert run_usage(cfg, ["next", "year"]) == 2
    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    run_usage(cfg, [], clear=True)
    assert "Kept." in capsys.readouterr().out
    assert run_usage(cfg, [], clear=True, yes=True) == 0
    assert "Deleted 1 rows" in capsys.readouterr().out


def test_registered_after_screen_reading(monkeypatch, tmp_path):
    import sys
    if sys.platform != "win32":
        pytest.skip("Windows tools")
    from nandi.config import load_config
    from nandi.tools import build_registry
    reg = build_registry(load_config())
    names = [t.name for t in reg.tools]
    # Its place in the model's tool list matters to qwen2.5:7b (see build_registry).
    assert names.index("app_usage") == names.index("screen_read") + 1
    tool = reg.tools[names.index("app_usage")]
    assert reg.dispatch("what apps did I use today")[0] is tool
    for t in reg.tools:
        for attr in ("store", "ltm"):
            h = getattr(t, attr, None)
            if h is not None:
                h.close()
