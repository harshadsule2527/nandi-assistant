"""Synthetic windows only. No access to the user's desktop or model is required."""

from contextlib import closing
from dataclasses import replace
import os
import sys
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools.desktop_windows import Unavailable, View, WindowsWorkspace
from nandi.tools.desktop_workspace import DesktopWorkspaceTool
from nandi.tools.permissions import Permissions


PAIR = "Arrange Notepad and Calculator side by side"
UNDO = "Undo desktop change"
AREA = (-1921, 20, 0, 1060)
LEFT, RIGHT = (-1921, 20, -961, 1060), (-961, 20, 0, 1060)


class Desktop:
    def __init__(self):
        self.front = 123
        self.views = {"notepad": View("notepad", 12, ("one",), AREA, (-1500, 80, -900, 650)),
                      "calculatorapp": View("calculatorapp", 13, ("two",), AREA, (-800, 90, -100, 730))}
        self.writes = []
        self.after = lambda: None

    def foreground(self):
        return self.front

    def read(self, app, scrolling):
        view = self.views[app]
        assert view.scrolling == scrolling
        return view

    def apply(self, before, target, stopped):
        assert self.views[before.app] == before
        assert not stopped()
        self.writes.append((before.app, target))
        self.views[before.app] = replace(before, position=target)
        self.after()
        return True

    def close(self):
        pass


@pytest.fixture
def assistant(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    cfg = load_config()
    cfg.data["memory"]["ltm"]["enabled"] = False
    cfg.data["models"]["default"] = "mock"
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n[apps]\ndeny=['excel.exe']")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model call")))
    with closing(app.build_orchestrator(cfg)) as o:
        tool = next(t for t in o.registry.tools if t.name == "desktop_workspace")
        tool.backend = Desktop()
        yield o, tool.backend


def confirm(o, text):
    review = o.handle(text, "s")
    assert "Say yes or no" in review, review
    return o.handle("yes", "s")


def test_private_voice_layout_and_session_undo(assistant):
    o, d = assistant
    def voice(text):
        turn = VoiceTurn()
        answer = "".join(turn.stream(lambda: o.handle_stream(text, "s")))
        assert turn.private_reply
        return answer

    assert o.registry.resolve_call("desktop_workspace", {"op": "snap"}) is None
    assert "desktop_click" not in o.registry.names()
    before = d.views.copy()
    review = voice("Hey Nandi, please " + PAIR)
    assert "Notepad on the left" in review and "Calculator on the right" in review
    assert not d.writes
    assert "verified" in voice("haan")
    assert d.writes == [("notepad", LEFT), ("calculatorapp", RIGHT)]
    assert "Already" in voice(PAIR)
    assert "No verified" in o.handle(UNDO, "other")
    assert "restore" in voice("desktop undo karo")
    assert "Restored" in voice("yes")
    assert d.views == before
    assert "No verified" in voice(UNDO)
    assert not o.memory.recent("s", 50)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())


@pytest.mark.parametrize("answer", ["no", "sure", "yes and open chrome", "haan then click send"])
def test_approval_is_exact_and_single_use(assistant, answer):
    o, d = assistant
    assert "Say yes" in o.handle(PAIR, "s")
    assert "cancelled" in o.handle(answer, "s")
    assert not o.awaiting_answer("s") and not d.writes
    assert not o.memory.recent("s", 50)


@pytest.mark.parametrize("command", ["snap Excel left", "snap Chrome left", "snap Notepadd right",
                                     "snap Password Manager left", "snap paint right and delete file",
                                     "put Notepad and Note Pad side by side", "scroll to 110% in Word",
                                     "scroll Excel to 50 percent", "scroll Notepad to top then click send"])
def test_no_fuzzy_or_compound_actions(assistant, command):
    o, d = assistant
    d.read = Mock(side_effect=AssertionError("must reject before inspecting the desktop"))
    assert o.handle(command, "s")
    d.read.assert_not_called()
    assert not d.writes and not o.awaiting_answer("s")
    assert not o.memory.recent("s", 10)


@pytest.mark.parametrize("field,value", [("identity", ("new",)), ("hwnd", 88), ("position", LEFT),
                                         ("area", (0, 0, 800, 600)), ("front", 444)])
def test_change_during_review_refuses_entire_pair(assistant, field, value):
    o, d = assistant
    assert "Say yes" in o.handle(PAIR, "s")
    if field == "front":
        d.front = value
    else:
        d.views["notepad"] = replace(d.views["notepad"], **{field: value})
    assert "verified" not in o.handle("yes", "s")
    assert not d.writes and not o.awaiting_answer("s")


def test_timeout_and_stale_undo(assistant):
    o, d = assistant
    o.confirm_timeout = 0
    assert "timed out" in confirm(o, "snap Notepad to the right")
    assert not d.writes
    o.confirm_timeout = 30
    assert "verified" in confirm(o, "snap Notepad right")
    assert "restore" in o.handle(UNDO, "s")
    d.views["notepad"] = replace(d.views["notepad"], position=LEFT)
    assert "changed" in o.handle("yes", "s")
    assert len(d.writes) == 1


def test_failure_of_second_window_rolls_back_only_first(assistant):
    o, d = assistant
    before = d.views.copy()
    apply = d.apply
    def fail_second(view, target, stopped):
        if view.app == "calculatorapp":
            raise OSError("Private title")
        return apply(view, target, stopped)
    d.apply = fail_second
    reply = confirm(o, PAIR)
    assert "original positions" in reply and "Private" not in reply
    assert d.views == before
    assert d.writes == [("notepad", LEFT), ("notepad", before["notepad"].position)]
    assert "No verified" in o.handle(UNDO, "s")


def test_interruption_rolls_back_first_before_starting_second(assistant):
    o, d = assistant
    before = d.views.copy()
    assert "Say yes" in o.handle(PAIR, "s")
    reply = "".join(o.handle_stream("yes", "s", cancelled=lambda: bool(d.writes)))
    assert "original positions" in reply
    assert d.views == before and all(name == "notepad" for name, _ in d.writes)


def test_partial_failure_never_overwrites_manual_adjustment(assistant):
    o, d = assistant
    def interrupt():
        if len(d.writes) == 2:
            d.views["notepad"] = replace(d.views["notepad"], position=RIGHT)
    d.after = interrupt
    assert "couldn't verify" in confirm(o, PAIR)
    assert d.views["notepad"].position == RIGHT
    assert [w[0] for w in d.writes] == ["notepad", "calculatorapp", "calculatorapp"]


def test_scroll_tolerates_rounding_but_undo_requires_same_position(assistant):
    o, d = assistant
    initial = replace(d.views["notepad"], position=12.0)
    d.views["notepad"] = initial
    def round_scroll():
        if len(d.writes) == 1:
            d.views["notepad"] = replace(initial, position=50.6)
    d.after = round_scroll
    assert "verified" in confirm(o, "scroll Notepad to 50 percent")
    assert "Restored" in confirm(o, UNDO)
    assert d.views["notepad"] == initial
    assert "verified" in confirm(o, "scroll to the bottom in Notepad")
    d.views["notepad"] = replace(initial, position=99.9)
    assert "changed" in o.handle(UNDO, "s")
    assert len(d.writes) == 3


def test_accessibility_failure_is_private_and_not_blindly_retried(assistant):
    o, d = assistant
    d.views["notepad"] = replace(d.views["notepad"], position=35.0)
    d.apply = Mock(side_effect=RuntimeError("private document title"))
    reply = confirm(o, "scroll Notepad to the top")
    assert "private" not in reply and "Stopped" in reply
    d.apply.assert_called_once()


@pytest.mark.skipif(sys.platform != "win32", reason="requires Win32")
def test_native_move_and_undo_on_two_hidden_fixture_windows(monkeypatch, tmp_path):
    """Only enumerate handles created here, never show or activate either window."""
    gui = pytest.importorskip("win32gui")
    con = pytest.importorskip("win32con")
    pytest.importorskip("psutil")
    from nandi import windows

    handles = {}
    tool = DesktopWorkspaceTool(Permissions({}, tmp_path), WindowsWorkspace())
    monkeypatch.setattr(windows, "app_windows", lambda: list(handles))
    monkeypatch.setattr(windows, "window_process", lambda h: (os.getpid(), handles[h]))
    monkeypatch.setattr(tool.backend, "foreground", lambda: 123)
    try:
        for name in ("notepad.exe", "calculatorapp.exe"):
            hwnd = gui.CreateWindowEx(0, "STATIC", "Synthetic", con.WS_OVERLAPPEDWINDOW,
                                      60, 60, 450, 300, 0, 0, 0, None)
            handles[hwnd] = name
            # Earlier slow tests can leave this thread marked unresponsive.
            # Poll each hidden window without consuming any queued messages.
            gui.PeekMessage(hwnd, 0, 0, con.PM_NOREMOVE)
        initial = [gui.GetWindowRect(h) for h in handles]
        for cmd in (PAIR, UNDO):
            args = dict(tool.match(cmd), session="s")
            assert tool.validate(args) is None
            assert tool.run(args).ok
            assert not any(gui.IsWindowVisible(h) for h in handles)
            if cmd == PAIR:
                first, second = [gui.GetWindowRect(h) for h in handles]
                assert first[2] == second[0] and first != initial[0]
        assert [gui.GetWindowRect(h) for h in handles] == initial
        handles[hwnd] = "notepad.exe"
        with pytest.raises(Unavailable, match="exactly one"):
            tool.backend.read("notepad", False)
    finally:
        tool.close()
        for hwnd in handles:
            gui.DestroyWindow(hwnd)


def test_manual_move_to_exact_target_is_not_claimed_or_undone(assistant):
    o, d = assistant
    def concurrent_move(view, target, stopped):
        d.views[view.app] = replace(view, position=target)
        return False
    d.apply = concurrent_move
    assert "changed" in confirm(o, "snap Notepad left")
    assert d.views["notepad"].position == LEFT
    assert "No verified" in o.handle(UNDO, "s")


def test_desktop_help_has_no_inspection_or_model(assistant):
    o, d = assistant
    d.foreground = Mock(side_effect=AssertionError("unexpected inspection"))
    result = o.handle("show desktop controls", "s")
    assert "VS Code" in result and "Excel" not in result and "Word" in result
    d.foreground.assert_not_called()


def test_hinglish_window_layout_and_undo(assistant):
    o, d = assistant
    before = d.views.copy()
    assert "Notepad" in o.handle("Desktop controls dikhao", "s")
    assert "Say yes" in o.handle("Notepad aur Calculator ko side by side rakho", "s")
    assert "verified" in o.handle("haan", "s")
    assert "Restored" in confirm(o, "desktop undo karo")
    assert d.views == before


def test_timeout_never_claims_rollback_or_replays_scroll(assistant):
    o, d = assistant
    d.views["notepad"] = replace(d.views["notepad"], position=80.0)
    d.apply = Mock(side_effect=TimeoutError)
    assert "couldn't verify" in confirm(o, "scroll to 30% in Notepad")
    d.apply.assert_called_once()
    assert "No verified" in o.handle(UNDO, "s")


def test_uia_scroll_reads_only_metadata_and_rechecks_control_identity(monkeypatch):
    from types import SimpleNamespace
    from nandi.tools import desktop_windows as native

    win = View("notepad", 14, (411,), AREA, LEFT)
    pattern = SimpleNamespace(VerticalScrollPercent=30.0, VerticalViewSize=20.0, VerticallyScrollable=True)
    def scroll(horizontal, vertical, waitTime):
        assert horizontal == -1.0 and waitTime == 0
        pattern.VerticalScrollPercent = vertical
    pattern.SetScrollPercent = Mock(side_effect=scroll)
    # There is deliberately no Name, Value or Text accessor here.
    control = SimpleNamespace(ControlType=50030, ProcessId=411, IsOffscreen=False, IsPassword=False,
                              IsEnabled=True, GetRuntimeId=lambda: [4, 2], GetPattern=lambda _: pattern)
    items = SimpleNamespace(Length=1, GetElement=lambda i: control)
    ia = Mock()
    ia.ElementFromHandle.return_value.FindAll.return_value = items
    auto = Mock()
    auto.Control.CreateControlFromElement.side_effect = lambda element: element
    auto._AutomationClient.instance.return_value.IUIAutomation = ia
    monkeypatch.setitem(sys.modules, "uiautomation", auto)
    monkeypatch.setitem(sys.modules, "uiautomation.uiautomation", auto)
    monkeypatch.setattr(native, "_window", lambda app, scrolling: win)
    backend = WindowsWorkspace()
    monkeypatch.setattr(backend._uia, "_call", lambda fn: fn())
    before = backend.read("notepad", True)
    assert before.position == 30.0
    control.GetRuntimeId = lambda: [5, 4]
    assert not backend.apply(before, 75.0, lambda: False)
    pattern.SetScrollPercent.assert_not_called()
    control.GetRuntimeId = lambda: [4, 2]
    assert backend.apply(before, 75.0, lambda: False)
    assert backend.read("notepad", True).position == 75.0
    pattern.SetScrollPercent.assert_called_once()
    items.Length = 2
    with pytest.raises(Unavailable):
        backend.read("notepad", True)
    items.Length = 1
    for field, value in [("IsPassword", True), ("ProcessId", 123), ("IsOffscreen", True), ("ControlType", 50000)]:
        with monkeypatch.context() as m:
            m.setattr(control, field, value)
            with pytest.raises(Unavailable):
                backend.read("notepad", True)
    backend.close()
