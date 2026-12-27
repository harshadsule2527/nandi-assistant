"""Replays from the Chrome / GitHub voice session. No browser or model needed."""
import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
from nandi.orchestrator.orchestrator import _claims_action
from nandi.tools import ToolRegistry, build_registry
from nandi.tools.browser_session import BrowserSessionTool, Observation, Tab, _at, _native
from nandi.tools.desktop_click import Window
from nandi.tools.permissions import Permissions
from nandi.tools.web import OpenWebsiteTool, WebSettings, chromium_profiles


class Browser:
    win = Window(22, "New Tab", "Google Chrome", "chrome", 32)
    available = True
    address = ""
    label = ""
    update = True
    loaded = True

    def __init__(self):
        self.profiles = {"Harsh": "Profile 3", "School": "Default"}
        self.launched = []
        self.focused = []
        self.pages = [Tab("Inbox", (11,), True), Tab("GitHub Dashboard", (12,), False)]

    def windows(self, include_minimized=False):
        return [self.win] if self.available and include_minimized else []

    def switch(self, win):
        self.focused.append(win)
        return True

    def open(self, url, browser, exe, folder):
        self.launched.append((url, browser, folder))
        if self.update:
            self.available = True
            self.address = url
            self.label = next((k for k, v in self.profiles.items() if v == folder), "")

    def front(self):
        return self.win if self.available else None

    def observe(self, win, url, profile):
        return Observation(bool(url and _at(self.address, url)), bool(profile and self.label == profile),
                           _at(self.address, "https://github.com/login"), self.loaded)

    def tabs(self, win):
        return self.pages

    def select(self, win, target):
        if self.update:
            self.pages = [replace(t, selected=t == target) for t in self.pages]
        return True


@pytest.fixture
def chrome(tmp_path):
    b = Browser()
    web = OpenWebsiteTool(WebSettings(github_repo="demo/project"), b.open,
                          lambda _: "chrome.exe", lambda _: b.profiles)
    perms = Permissions({}, tmp_path)
    tool = BrowserSessionTool(web, perms, b, wait=0)
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp_path / "memory.db"),
                        registry=ToolRegistry([tool, web]), permissions=perms)
    try:
        yield b, orch
    finally:
        orch.memory.close()


def test_real_phrases(chrome):
    b, orch = chrome
    def say(text):
        assert orch.classify_intent(text) == "browser_session"
        return orch.handle(text, "voice")

    assert "in front" in say("Open Chrome for me.")
    assert "couldn't match" in say("Now open the profile with name Shantano.")
    assert "Harsh" in say("Nandi, open the first profile.")
    assert "in front" in say("Nandi, open the existing Chrome, which is already opened.")
    assert "in front" in say("I want you to open the Chrome since the Chrome browser is already opened.")
    assert "in front" in orch.handle("in the background. I just want you to open that again.", "voice")
    assert len(b.focused) == 4 and not b.launched
    assert "Should I open the Chrome profile named Harsh" in say("Open the profile with name bharsh.")
    assert not b.launched
    assert "Harsh" in orch.handle("Yes.", "voice")
    assert "asking you to sign in" in say("Uh just login to my github.")
    assert "Repositories page for demo" in say("Repositories Tab.")
    for _ in range(2):
        assert "no browser action" in orch.handle("Yes.", "voice")
    target = "https://github.com/demo?tab=repositories"
    assert b.launched == [(url, "chrome", "Profile 3") for url in ("", "https://github.com/login", target)]
    b.address = "github.com/"
    assert "can't see" in say("The repositories tab is not opened yet.")
    assert len(b.launched) == 3
    assert "demo" in say("Inside GitHub, I want you to open repositories.")
    assert b.launched[-1] == (target, "chrome", "Profile 3")


def test_profiles_are_session_scoped_and_rechecked(chrome):
    b, orch = chrome
    assert "Harsh" in orch.handle("open the first profile", "a")
    b.profiles["Harsh"] = "Profile 9"
    assert "changed" in orch.handle("yes", "a")
    assert not b.launched
    assert "Harsh" in orch.handle("open profile named Harsh", "a")
    orch.handle("open github", "b")
    assert b.launched[-1][-1] is None
    orch.handle("open project issues on GitHub", "a")
    assert b.launched[-1] == ("https://github.com/demo/project/issues", "chrome", "Profile 9")
    del b.profiles["Harsh"]
    assert "changed" in orch.handle("repositories tab", "a")
    assert len(b.launched) == 3


def test_pipecat_replacement_command_and_confirmation(chrome):
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import LLMContextFrame, LLMTextFrame
    from pipecat.processors.frame_processor import FrameDirection
    from nandi.voice_pipecat import _build_nandi_llm_processor

    b, orch = chrome
    processor = _build_nandi_llm_processor(orch, "s", ["hey nandi", "nandi"])
    history, spoken = [], []

    async def collect(frame, direction=None):
        if isinstance(frame, LLMTextFrame):
            spoken.append(frame.text)

    processor.push_frame = collect

    async def say(phrase):
        history.append({"role": "user", "content": phrase})
        spoken.clear()
        context = SimpleNamespace(get_messages=lambda: history)
        await processor.process_frame(LLMContextFrame(context=context), FrameDirection.DOWNSTREAM)
        reply = "".join(spoken)
        history.append({"role": "assistant", "content": reply})
        return reply

    async def scenario():
        # No speech-start acknowledgement between turns. A new command must replace the fragment.
        await say("I was going to ask you something")
        assert "named Harsh" in await say("Now open the first profile.")
        assert not b.launched
        assert "Harsh" in await say("Yes.")
        assert "Repositories page" in await say("Repositories tab.")
        assert b.launched == [("", "chrome", "Profile 3"),
                              ("https://github.com/demo?tab=repositories", "chrome", "Profile 3")]
    asyncio.run(scenario())


def test_failed_observation_is_not_success(chrome):
    b, orch = chrome
    b.available = b.update = False
    assert "couldn't find" in orch.handle("open existing chrome", "s")
    assert not b.launched
    assert "couldn't verify" in orch.handle("open Chrome", "s")
    b.available = True
    b.address = "github.com/login"
    assert "asking you to sign in" in orch.handle("open GitHub repositories", "s")
    b.address = "github.com/demo?tab=stars"
    assert "couldn't verify" in orch.handle("Repositories tab", "s")
    b.address = "github.com/demo?tab=repositories"
    b.loaded = False
    assert "couldn't verify the page loaded" in orch.handle("Repositories tab", "s")


def test_agent_uses_the_same_gate_without_model_supplied_url_or_folder(chrome):
    b, orch = chrome
    tool, args = orch.registry.resolve_call("control_chrome", {"action": "profile", "number": 1,
        "folder": "Default", "confirm": False, "url": "https://example.org"})
    assert args == {"action": "profile", "number": 1}
    assert "Should I" in orch._run_tool(tool, args, "s")
    assert not b.launched
    assert "cancelled" in orch.handle("no", "s")
    assert not b.launched


def test_site_and_profile_routed_together(chrome):
    b, orch = chrome
    assert "Harsh" in orch.handle("Open GitHub.com in Chrome using the bharsh profile", "s")
    assert not b.launched
    orch.handle("yes", "s")
    assert b.launched[-1][-1] == "Profile 3"
    assert b.launched[-1][0].lower() == "https://github.com"
    assert "Harsh" in orch.handle("Open Harsh profile in Chrome", "s")
    assert "Should I" in orch.handle("Open Chrome with the first profile", "s")


def test_tab_selection_checks_readback_and_duplicates(chrome):
    b, orch = chrome
    assert "Inbox" in orch.handle("list chrome tabs", "s")
    assert "showing the GitHub" in orch.handle("switch to the GitHub tab", "s")
    b.update = False
    assert "couldn't verify" in orch.handle("open the first tab", "s")
    b.pages.append(Tab("GitHub Issues", (13,), False))
    assert "single tab" in orch.handle("switch to the GitHub tab", "s")
    assert not b.launched


def test_native_toolbar_excludes_page_content():
    def tree(*ids):
        if ids:
            return SimpleNamespace(ControlType=ids[0], NativeWindowHandle=42 if len(ids) == 1 else 0,
                                   GetParentControl=lambda: tree(*ids[1:]))
    assert _native(tree(50004, 50021, 50032), 42, toolbar=True)
    assert _native(tree(50019, 50033), 42)
    assert not _native(tree(50019, 50032), 99)
    assert not _native(tree(50004, 50021, 50030, 50032), 42, toolbar=True)
    assert not _native(tree(50019, 50030, 50032), 42)
    assert not _native(tree(50004, 50032), 42, toolbar=True)


def test_exact_address():
    url = "https://github.com/demo?tab=repositories"
    assert _at("github.com/demo?tab=repositories", url)
    for wrong in ["http://github.com", "https://github.com.evil.test", "https://github.com@evil.test"]:
        assert not _at(wrong + "/demo?tab=repositories", url)
    assert not _at("github.com/demo", url)
    assert not _at("github.com/other?tab=repositories", url)


def test_picker_order(tmp_path):
    info = {"Default": {"name": "Other"}, "Profile 2": {"name": "First"}, "../": {}}
    (tmp_path / "Local State").write_text(json.dumps({"profile": {
        "info_cache": info, "profiles_order": ["Profile 2", "Default"]}}))
    assert list(chromium_profiles(tmp_path).items()) == [("First", "Profile 2"), ("Other", "Default")]


@pytest.mark.parametrize("text", ["Switching to the Repositories tab in GitHub.",
                                 "Logged into GitHub and opened the Repositories tab.",
                                 "I've switched to Chrome.", "I clicked Repositories.",
                                 "You’re now signed in.", "Okay, navigating to GitHub."])
def test_unverified_browser_claims(text):
    assert _claims_action(text)


def test_registration():
    import sys
    if sys.platform != "win32":
        pytest.skip("Windows only")
    config = load_config()
    config.data["privacy"]["local_only"] = False
    registry = build_registry(config)
    for text in ("Nandi, open the first profile.", "Open the profile with name bharsh.",
                 "Open Chrome for me.", "Repositories Tab.", "Uh just login to my github.",
                 "Inside GitHub, I want you to open repositories.", "open the existing Chrome"):
        assert registry.dispatch(text)[0].name == "browser_session", text
    assert registry.dispatch("open youtube.com in Chrome")[0].name == "open_website"
