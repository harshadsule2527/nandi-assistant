"""Tests for the Phase 2 PC-control tools, confirmation flow and audit log."""

import os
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
from nandi.tools.app_launch import AppLaunchTool
from nandi.tools.command_runner import CommandRunnerTool
from nandi.tools.file_ops import FileOpsTool
from nandi.tools.permissions import Permissions


def _perms(root: Path, **sections) -> Permissions:
    data = {"confirmation": {"require_for": ["delete", "move", "run_command"]}}
    data.update(sections)
    return Permissions(data, root)


def _orch(tmp: Path, perms: Permissions, tools, timeout=60):
    orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp / "m.db"),
                        registry=ToolRegistry(tools), permissions=perms,
                        audit=AuditLog(tmp / "a.db"))
    orch.confirm_timeout = timeout
    return orch


def _close(orch):
    orch.memory.close()
    orch.audit.close()


# -- permissions ---------------------------------------------------------------

def test_command_allow_list_matches_whole_tokens():
    p = _perms(Path("."), commands={"allow": ["git status"]})
    assert p.is_command_allowed("git status")
    assert p.is_command_allowed("GIT status -s")
    assert not p.is_command_allowed("git push")
    assert not p.is_command_allowed("git statusx")


# -- app launch ----------------------------------------------------------------

def _fake_index(perms, apps):
    from nandi.tools.app_index import AppEntry, AppIndex
    scan = lambda: {k.lower(): AppEntry(k, v, "startapps") for k, v in apps.items()}  # noqa: E731
    return AppIndex(aliases=perms.allowed_apps(), deny=perms.denied_apps(),
                    scanners=[scan], background=False)


def test_app_launch_opens_installed_apps_and_respects_deny():
    launched = []
    perms = _perms(Path("."), apps={"deny": ["registry editor"]})
    index = _fake_index(perms, {"Spotify": "shell:AppsFolder\\Spotify",
                                "Google Chrome": "chrome.lnk",
                                "Registry Editor": "regedit.exe"})
    tool = AppLaunchTool(perms, launcher=launched.append, index=index)
    assert tool.run(tool.match("open note pad")).ok       # built-in + STT-style slip
    assert tool.run(tool.match("launch spotify")).ok      # any installed app
    assert tool.run(tool.match("open chrome")).ok         # nickname -> "Google Chrome"
    assert launched == ["notepad.exe", "shell:AppsFolder\\Spotify", "chrome.lnk"]
    assert tool.validate(tool.match("open registry editor")) is not None  # deny list
    assert tool.match("start a timer") is None            # "start" needs a confident match
    assert tool.match("open my resume") is None           # not an app: left for files/the model
    assert tool.args_for("open_app", {"name": "Spotify"})["app"] == "Spotify"


def test_my_or_the_can_be_part_of_an_app_name():
    # Live, 2026-12-11: "open my computer" dropped the "my", fuzzy-matched "computer" and
    # opened Computer Management, though "my computer" is Nandi's nickname for File Explorer.
    perms = _perms(Path("."), apps={"allow": {"the hub": "hub.exe"}})
    index = _fake_index(perms, {"Computer Management": "compmgmt.msc",
                                "Calculator": "calc.exe", "Spotify": "spotify.lnk"})
    tool = AppLaunchTool(perms, launcher=lambda target: None, index=index)
    assert tool.match("open my computer")["app"] == "File Explorer"
    assert tool.match("Open my computer.")["target"] == "explorer.exe"
    assert tool.match("open the hub")["target"] == "hub.exe"          # your alias, "the" and all
    assert tool.match("open the calculator")["app"] == "Calculator"   # "the" still just goes
    assert tool.match("launch my spotify app")["app"] == "Spotify"
    assert tool.match("open computer management")["app"] == "Computer Management"
    assert index.find_exact("my computer").name == "File Explorer"
    assert index.find_exact("computer") is None                       # exact means exact


# -- command runner ------------------------------------------------------------

def test_command_runner_requires_confirmation_then_runs():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        perms = _perms(tmp, commands={"allow": [f'"{sys.executable}" -c']})
        tool = CommandRunnerTool(perms)
        orch = _orch(tmp, perms, [tool])
        try:
            cmd = f'"{sys.executable}" -c "print(41+1)"'
            assert not orch.awaiting_answer("s")
            ask = orch.handle(f"run command {cmd}", "s")
            assert ask.startswith("Should I run the command")
            assert orch.awaiting_answer("s")         # voice then passes a bare "okay" on
            done = orch.handle("Yes.", "s")
            assert "42" in done and not orch.awaiting_answer("s")
            statuses = [r["status"] for r in orch.audit.recent()]
            assert statuses == ["ran", "awaiting_confirmation"]
        finally:
            _close(orch)


def test_command_runner_rejects_unlisted_and_chained():
    perms = _perms(Path("."), commands={"allow": ["git status"]})
    tool = CommandRunnerTool(perms)
    assert tool.validate({"command": "git push"}) is not None
    assert tool.validate({"command": "git status && del x"}) is not None
    assert tool.match("run me through the plan") is None   # bare "run" ignores chat


# -- confirmation flow ---------------------------------------------------------

def test_no_cancels_and_other_text_supersedes():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        perms = _perms(tmp, commands={"allow": ["git status"]})
        orch = _orch(tmp, perms, [CommandRunnerTool(perms)])
        try:
            orch.handle("run command git status", "s")
            assert orch.handle("no", "s") == "Okay, cancelled."
            orch.handle("run command git status", "s")
            chat = orch.handle("tell me a joke", "s")   # moving on drops the action
            assert "[mock]" in chat
            assert "[mock]" in orch.handle("yes", "s")  # nothing pending any more
        finally:
            _close(orch)



def test_hinglish_answers_to_should_i(monkeypatch):
    pytest.importorskip("send2trash")
    import nandi.tools.file_ops as file_ops
    trashed = []
    monkeypatch.setattr(file_ops, "_trash", lambda p: trashed.append(p))
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        work, perms = _file_env(tmp)
        orch = _orch(tmp, perms, [FileOpsTool(perms)])
        try:
            orch.handle("delete notes.txt", "s")
            assert orch.handle("mat karo yaar", "s") == "Okay, cancelled."
            assert trashed == []
            orch.handle("delete notes.txt", "s")
            assert "Recycle Bin" in orch.handle("haan, kar do", "s")
            assert trashed == [(work / "notes.txt").resolve()]
        finally:
            _close(orch)

def test_confirmation_expires():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        perms = _perms(tmp, commands={"allow": ["git status"]})
        orch = _orch(tmp, perms, [CommandRunnerTool(perms)], timeout=-1)
        try:
            orch.handle("run command git status", "s")
            assert "timed out" in orch.handle("yes", "s")
        finally:
            _close(orch)


# -- file ops ------------------------------------------------------------------

def _file_env(tmp: Path):
    work = tmp / "work"
    (work / "archive").mkdir(parents=True)
    (work / "notes.txt").write_text("hi", encoding="utf-8")
    perms = _perms(tmp, filesystem={"allow_write": [str(work)]})
    return work, perms


def test_file_ops_mkdir_copy_no_overwrite():
    with tempfile.TemporaryDirectory() as d:
        work, perms = _file_env(Path(d))
        tool = FileOpsTool(perms)
        assert tool.run(tool.match("create folder drafts")).ok
        assert (work / "drafts").is_dir()
        assert tool.run(tool.match("copy notes.txt to archive")).ok
        assert (work / "archive" / "notes.txt").read_text(encoding="utf-8") == "hi"
        again = tool.match("copy notes.txt to archive")
        assert "already exists" in tool.validate(again).message


def test_file_ops_denies_outside_allow_write():
    with tempfile.TemporaryDirectory() as d:
        work, perms = _file_env(Path(d))
        outside = Path(d) / "secret.txt"
        outside.write_text("x", encoding="utf-8")
        tool = FileOpsTool(perms)
        assert "not allowed" in tool.validate(tool.match(f'delete "{outside}"')).message
        assert "root folder" in tool.validate(tool.match(f'delete "{work}"')).message


def test_file_ops_move_and_rename_confirmed():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        work, perms = _file_env(tmp)
        orch = _orch(tmp, perms, [FileOpsTool(perms)])
        try:
            assert orch.handle("rename notes.txt to ideas.txt", "s").startswith("Should I move")
            assert (work / "notes.txt").exists()          # nothing happened yet
            orch.handle("go ahead", "s")
            assert (work / "ideas.txt").exists() and not (work / "notes.txt").exists()
        finally:
            _close(orch)


def test_file_ops_delete_goes_to_trash(monkeypatch):
    pytest.importorskip("send2trash")
    import nandi.tools.file_ops as file_ops
    trashed = []
    monkeypatch.setattr(file_ops, "_trash", lambda p: trashed.append(p))
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        work, perms = _file_env(tmp)
        orch = _orch(tmp, perms, [FileOpsTool(perms)])
        try:
            assert "Recycle Bin" in orch.handle("delete notes.txt", "s")
            assert "Recycle Bin" in orch.handle("yes", "s")
            assert trashed == [(work / "notes.txt").resolve()]
        finally:
            _close(orch)
