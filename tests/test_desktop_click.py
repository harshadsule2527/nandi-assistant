"""Desktop clicks: parsing, finding the window and the control, safety, and the yes/no flow."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pytest

from nandi.audit import AuditLog
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.desktop_click import Clickable, DesktopClickTool, Window, best_match, parse
from nandi.tools.permissions import Permissions

CHROME = Window(1, "GitHub - Google Chrome", "Google Chrome", "chrome", 100)
NOTEPAD = Window(2, "notes.txt - Notepad", "Notepad", "notepad", 200)
TERMINAL = Window(3, "PowerShell", "Windows Terminal", "windowsterminal", 999)
KEEPASS = Window(4, "Database - KeePassXC", "KeePassXC", "keepassxc", 300)
WHATSAPP = Window(5, "WhatsApp", "WhatsApp", "whatsapp.root", 400)


def B(name, kind="button", enabled=True, nth=0):
    return Clickable(name, kind, enabled, nth)


class FakeDesktop:
    def __init__(self, windows=None, controls=None):
        self.wins = windows if windows is not None else [TERMINAL, CHROME, NOTEPAD, KEEPASS, WHATSAPP]
        self.ctrls = controls if controls is not None else {
            1: [B("Back"), B("Reload"), B("Bookmark this tab"), B("Downloads", "link"),
                B("Sign in", "link"), B("Delete repository"), B("Settings", "tab")],
            2: [B("File", "menu item"), B("Save"), B("Don't save"), B("Word wrap", "checkbox")],
            3: [B("New tab")],
            4: [B("OK")],
            5: [],
        }
        self.clicked = []

    def windows(self):
        return list(self.wins)

    def controls(self, hwnd):
        return list(self.ctrls[hwnd])

    def act(self, hwnd, target):
        if not any(c.name == target.name and c.kind == target.kind for c in self.ctrls[hwnd]):
            raise LookupError(target.name)
        self.clicked.append((hwnd, target.name))
        return "invoke"


def _tool(desk=None, deny=()):
    perms = Permissions({"apps": {"deny": list(deny)}}, Path("."))
    return DesktopClickTool(perms, backend=desk or FakeDesktop(), own_pids={999})


# -- parsing --------------------------------------------------------------------------------

@pytest.mark.parametrize("text,target,app", [
    ("click save", "save", None),
    ("Click on the Downloads link", "Downloads", None),
    ("tap the OK button", "OK", None),
    ("click sign in", "sign in", None),
    ("click sign in in chrome", "sign in", "chrome"),
    ("click sign in on the chrome window", "sign in", "chrome"),
    ("click the log in button", "log in", None),
    ("press the Save button in Notepad", "Save", "Notepad"),
    ("can you click the reload button for me?", "reload", None),
    ("click turn on", "turn on", None),
])
def test_parse_click(text, target, app):
    args = parse(text)
    assert (args["action"], args["target"], args["app"]) == ("click", target, app)


@pytest.mark.parametrize("text,app", [
    ("what can I click", None), ("what can I click in Chrome", "Chrome"),
    ("what's clickable here", None), ("what buttons are there in notepad", "notepad"),
    ("list the buttons", None),
])
def test_parse_list(text, app):
    assert parse(text) == {"action": "list", "target": "", "app": app, "said": ""}


@pytest.mark.parametrize("text", ["press play", "click", "how do I click on a laptop",
                                  "open chrome", "what's on my screen"])
def test_not_clicks(text):
    assert parse(text) is None


def test_model_arguments():
    tool = _tool()
    assert tool.args_for("click_in_app", {"target": "Save", "app": "Notepad"}) == \
        {"action": "click", "target": "Save", "app": "Notepad", "said": "Save"}
    assert tool.args_for("click_in_app", {"target": ""}) is None
    assert tool.args_for("list_buttons", {}) == {"action": "list", "target": "", "app": None, "said": ""}


# -- matching -------------------------------------------------------------------------------

def test_best_match_prefers_exact_then_words_then_spelling():
    ctrls = [B("Save as", "menu item"), B("Save"), B("Bookmark this tab"), B("Downloads", "link"),
             B("Reload", enabled=False), B("Reload", "menu item")]
    assert best_match("save", ctrls).name == "Save"
    assert best_match("save button", ctrls) == B("Save")
    assert best_match("bookmark", ctrls).name == "Bookmark this tab"
    assert best_match("downlods", ctrls).name == "Downloads"
    assert best_match("reload", ctrls) == B("Reload", "menu item")   # the enabled one
    assert best_match("frobnicate", ctrls) is None


# -- validate / confirm / run ---------------------------------------------------------------

def test_click_in_the_front_app_skips_nandis_own_window():
    desk = FakeDesktop()
    tool = _tool(desk)
    args = parse("click reload")
    assert tool.validate(args) is None
    assert args["found"]["app"] == "Google Chrome"          # not the terminal in front
    assert tool.confirm_action_for(args) == "click"
    assert tool.describe(args) == 'click "Reload" in Google Chrome'
    r = tool.run(args)
    assert r.ok and r.message == 'Clicked "Reload" in Google Chrome.'
    assert desk.clicked == [(1, "Reload")]


def test_click_in_a_named_app():
    desk = FakeDesktop()
    tool = _tool(desk)
    args = parse("press the save button in notepad")
    assert tool.validate(args) is None
    tool.run(args)
    assert desk.clicked == [(2, "Save")]


@pytest.mark.parametrize("said", ["click delete repository in chrome", "click don't save in notepad",
                                  "click the red one"])
def test_risky_labels_ask(said):
    desk = FakeDesktop()
    desk.ctrls[1].append(B("The red one: Delete"))
    tool = _tool(desk)
    args = parse(said)
    assert tool.validate(args) is None
    assert tool.confirm_action_for(args) == "click_risky"


def test_whole_phrase_is_the_label_when_no_such_app():
    desk = FakeDesktop()
    desk.ctrls[1].append(B("Log in on Google"))
    tool = _tool(desk)
    args = parse("click log in on google")
    assert tool.validate(args) is None
    assert args["found"]["name"] == "Log in on Google"


def test_missing_app_says_so():
    r = _tool().validate(parse("click save in spotify"))
    assert r is not None and "can't see an open spotify window" in r.message


def test_never_clicks_in_password_managers_or_denied_apps():
    assert "never list" in _tool().validate(parse("click ok in keepassxc")).message
    assert "never list" in _tool(deny=["Notepad"]).validate(parse("click save in notepad")).message


def test_apps_that_hide_their_buttons():
    r = _tool().validate(parse("click send in whatsapp"))
    assert "doesn't show Windows its buttons" in r.message


def test_not_found_lists_what_is_there_and_greyed_out():
    desk = FakeDesktop()
    desk.ctrls[2].append(B("Print", enabled=False))
    tool = _tool(desk)
    r = tool.validate(parse("click frobnicate in notepad"))
    assert r.message.startswith('I couldn\'t find "frobnicate" in Notepad. I can see "File", "Save"')
    assert tool.validate(parse("click print in notepad")).message == '"Print" in Notepad is greyed out right now.'


def test_window_changed_after_asking():
    desk = FakeDesktop()
    tool = _tool(desk)
    args = parse("click delete repository in chrome")
    assert tool.validate(args) is None
    desk.ctrls[1] = [B("Back")]                     # the page moved on
    assert "changed" in tool.validate(args).message


def test_gone_at_click_time():
    desk = FakeDesktop()
    tool = _tool(desk)
    args = parse("click reload in chrome")
    tool.validate(args)
    desk.ctrls[1] = []
    assert not tool.run(args).ok


def test_list_buttons_first():
    r = _tool().run(parse("what can I click in notepad"))
    assert r.ok and r.message == 'In Notepad I can click "Save", "Don\'t save", "File" and "Word wrap".'


# -- the yes/no flow through the orchestrator -----------------------------------------------

def _orch(tmp, tool, require=()):
    perms = Permissions({"confirmation": {"require_for": list(require)}}, tmp)
    return Orchestrator(load_config(), MockBackend(), MemoryStore(tmp / "m.db"),
                        registry=ToolRegistry([tool]), permissions=perms, audit=AuditLog(tmp / "a.db"))


def test_plain_click_runs_and_risky_click_asks_whatever_require_for_says():
    desk = FakeDesktop()
    with tempfile.TemporaryDirectory() as d:
        orch = _orch(Path(d), _tool(desk), require=[])
        try:
            assert orch.handle("click reload in chrome", "s") == 'Clicked "Reload" in Google Chrome.'
            assert orch.handle("click delete repository in chrome", "s") == \
                'Should I click "Delete repository" in Google Chrome? Say yes or no.'
            assert desk.clicked == [(1, "Reload")]
            assert orch.handle("yes", "s") == 'Clicked "Delete repository" in Google Chrome.'
            assert desk.clicked[-1] == (1, "Delete repository")
        finally:
            orch.memory.close(); orch.audit.close()


def test_every_click_asks_when_click_is_required():
    desk = FakeDesktop()
    with tempfile.TemporaryDirectory() as d:
        orch = _orch(Path(d), _tool(desk), require=["click"])
        try:
            assert orch.handle("click reload in chrome", "s").startswith('Should I click "Reload"')
            assert orch.handle("no", "s") == "Okay, cancelled."
            assert desk.clicked == []
        finally:
            orch.memory.close(); orch.audit.close()


def test_yes_after_the_window_changed_clicks_nothing():
    desk = FakeDesktop()
    with tempfile.TemporaryDirectory() as d:
        orch = _orch(Path(d), _tool(desk))
        try:
            orch.handle("click delete repository in chrome", "s")
            desk.ctrls[1] = [B("Back"), B("Delete", "button")]
            assert "changed" in orch.handle("yes", "s")
            assert desk.clicked == []
        finally:
            orch.memory.close(); orch.audit.close()


# -- wiring ---------------------------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="Windows tools")
def test_registered_and_reached_by_its_phrases():
    from nandi.tools import build_registry
    config = load_config()
    config.data["privacy"]["local_only"] = False  # exercise the external desktop tools
    reg = build_registry(config)
    try:
        names = reg.names()
        # Its place in the model's tool list matters to qwen2.5:7b (see build_registry).
        assert names.index("desktop_click") == names.index("app_usage") + 1
        for said in ("click save", "what can I click", "press the OK button in notepad"):
            assert reg.dispatch(said)[0].name == "desktop_click", said
    finally:
        for t in reg.tools:
            for attr in ("store", "ltm"):
                h = getattr(t, attr, None)
                if h is not None:
                    h.close()
