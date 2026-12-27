"""Desktop commands through dispatch, confirmation and a changing Windows UI."""
from __future__ import annotations

from dataclasses import replace

import pytest

from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.desktop_click import Clickable, Window
from nandi.tools.desktop_control import DesktopControlTool, Field
from nandi.tools.permissions import Permissions
from nandi.tools.web import OpenWebsiteTool, WebSettings


class Desktop:
    win = Window(3, "GitHub - Google Chrome", "Google Chrome", "chrome", 33)

    def __init__(self):
        self.actions = []
        self.labels = ["Issues", "Merge pull request", "Commit changes"]
        self.inputs = [Field("Title", (1, 2), True, True)]

    def windows(self):
        return [self.win]

    def controls(self, hwnd):
        return [Clickable(label, "button", True, 0) for label in self.labels]

    def act(self, hwnd, target):
        assert target.name in self.labels
        self.actions.append(target.name)
        if target.name == "Issues":
            self.labels = ["New issue"]
        if target.name == "New issue":
            self.labels = ["Create issue"]
        return "invoke"

    def fields(self, win):
        return self.inputs

    def fill(self, win, identity, text):
        self.actions.append((identity, text))
        return True

    def switch(self, win):
        self.actions.append("switch")
        return True

    def resize(self, win, action):
        self.actions.append(action)
        return True

    def scroll(self, win, down):
        self.actions.append("down" if down else "up")
        return True


@pytest.fixture
def desktop(tmp_path):
    desk = Desktop()
    perms = Permissions({}, tmp_path)
    tool = DesktopControlTool(perms, desk, own_pids=set())
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "memory.db"),
                        registry=ToolRegistry([tool]), permissions=perms)
    try:
        yield desk, orch, tool
    finally:
        orch.memory.close()


def test_steps_see_new_controls_and_resume_after_each_confirmation(desktop):
    desk, orch, _ = desktop
    answer = orch.handle("switch to Chrome then click Issues then click New issue "
                         "then type Missing sound into the Title field then click Create issue", "s")
    assert desk.actions == ["switch", "Issues", "New issue"]
    assert 'Should I type "Missing sound"' in answer
    assert 'Should I click "Create issue"' in orch.handle("yes", "s")
    assert desk.actions[-1] == ((1, 2), "Missing sound")
    orch.handle("no", "s")
    assert "Create issue" not in desk.actions


def test_no_step_after_missing_control_or_excessive_chain(desktop):
    desk, orch, _ = desktop
    orch.handle("click missing then scroll down", "s")
    assert not desk.actions
    orch.handle(" then ".join(["scroll down"] * 7), "s")
    assert not desk.actions
    orch.handle("scroll down in Chrome then scroll up", "s")
    assert desk.actions == ["down", "up"]


def test_window_management_and_interruption(desktop):
    from nandi.orchestrator import TurnInterrupted

    desk, orch, _ = desktop
    orch.handle("maximize Chrome then minimize Chrome then restore Chrome", "s")
    assert desk.actions == ["maximize", "minimize", "restore"]
    with pytest.raises(TurnInterrupted):
        list(orch.handle_stream("switch to Chrome then click Issues", "s",
                                cancelled=lambda: "switch" in desk.actions))
    assert desk.actions[-1] == "switch" and "Issues" not in desk.actions


def test_credential_apps_block_text_and_screen_tasks(desktop):
    desk, orch, _ = desktop
    desk.win = Window(2, "Vault", "KeePassXC", "keepassxc", 222)
    orch.backend = LocalPlanner(["1"])
    for command in ("list fields", "type test into the Title field", "screen task click Issues"):
        orch.handle(command, "s")
    assert not orch.backend.requests and not desk.actions and not orch.awaiting_answer("s")


@pytest.mark.parametrize("change", ["tab", "pid", "field", "filled", "ambiguous"])
def test_field_must_still_be_the_one_approved(desktop, change):
    desk, orch, _ = desktop
    assert "Should I" in orch.handle("fill the Title field in Chrome with Hello", "s")
    if change == "tab":
        desk.win = replace(desk.win, title="Another tab")
    elif change == "pid":
        desk.win = replace(desk.win, pid=44)
    elif change == "field":
        desk.inputs = [replace(desk.inputs[0], identity=(8, 9))]
    elif change == "filled":
        desk.inputs = [replace(desk.inputs[0], empty=False)]
    else:
        desk.inputs *= 2
    orch.handle("yes", "s")
    assert not desk.actions


@pytest.mark.parametrize("label", ["Merge pull request", "Commit changes"])
def test_github_mutations_confirm_and_recheck_the_page(desktop, label):
    desk, orch, _ = desktop
    assert "Should I" in orch.handle("click " + label, "s")
    desk.win = replace(desk.win, title="Different repository")
    assert "changed" in orch.handle("yes", "s")
    assert not desk.actions


def test_model_cannot_supply_a_window_handle_or_skip_permissions(desktop):
    desk, orch, tool = desktop
    args = tool.args_for("desktop_control", {"action": "fill", "field": "Title",
                          "value": "Test", "identity": "forged", "remaining": ["click"]})
    assert "identity" not in args and "remaining" not in args
    assert "Should I" in orch._run_tool(tool, args, "s")
    assert not desk.actions
    assert tool.args_for("desktop_control", {"action": "keys"}) is None
    assert tool.args_for("desktop_control", {"action": "scroll", "direction": "enter"}) is None
    assert "non-sensitive" in orch.handle("type example into the password field", "s")
    assert not desk.actions and not orch.awaiting_answer("s")


class LocalPlanner:
    name, host, model = "ollama", "http://127.0.0.1:11434", "local"

    def __init__(self, answers):
        self.answers = iter(answers)
        self.requests = []

    def generate(self, messages, **options):
        self.requests.append(messages[-1].content)
        yield next(self.answers)


def test_goal_uses_fresh_windows_and_asks_before_each_click(desktop):
    desk, orch, _ = desktop
    desk.labels = ["Issues"]
    orch.backend = planner = LocalPlanner(["1", "1", "0"])
    assert 'Should I click "Issues"' in orch.handle("screen task in Chrome, find new issue", "s")
    assert not desk.actions
    assert 'Should I click "New issue"' in orch.handle("yes", "s")
    assert "New issue" in planner.requests[1]
    assert "No further click" in orch.handle("yes", "s")
    assert desk.actions == ["Issues", "New issue"]


@pytest.mark.parametrize("text", ["In Chrome, open the issues section", "On this page, find issues"])
def test_natural_screen_request_uses_local_planner(desktop, text):
    desk, orch, _ = desktop
    desk.labels = ["Issues"]
    orch.backend = LocalPlanner(["1"])
    assert 'Should I click "Issues"' in orch.handle(text, "s")
    assert not desk.actions


@pytest.mark.parametrize("answer", ["-1", "100", "click Delete", '{"command":"execute"}'])
def test_screen_task_refuses_arbitrary_output(desktop, answer):
    desk, orch, _ = desktop
    orch.backend = LocalPlanner([answer])
    orch.handle("screen task find issues", "s")
    assert not desk.actions and not orch.awaiting_answer("s")


def test_no_screen_labels_go_to_a_remote_backend(desktop):
    desk, orch, _ = desktop
    orch.backend = LocalPlanner(["1"])
    orch.backend.host = "https://example.org"
    assert "local Ollama" in orch.handle("screen task find issues", "s")
    assert not desk.actions and not orch.backend.requests


@pytest.mark.parametrize("phrase,path", [
    ("open Nandi issues on GitHub", "demo/nandi-assistant/issues"),
    ("open Nandi pull request 42 in Chrome", "demo/nandi-assistant/pull/42"),
    ("open the Nandi GitHub repository", "demo/nandi-assistant"),
    ("open Nandi new issue", "demo/nandi-assistant/issues/new"),
    ("open a new issue on GitHub for Nandi", "demo/nandi-assistant/issues/new"),
    ("search GitHub for Windows automation in Chrome", "search?q=Windows+automation"),
    ("open GitHub notifications", "notifications"),
])
def test_github_navigation(phrase, path):
    tool = OpenWebsiteTool(WebSettings(github_repo="demo/nandi-assistant"))
    assert tool.match(phrase)["url"] == "https://github.com/" + path
