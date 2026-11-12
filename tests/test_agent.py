"""Tests for model-driven tool calling, file open, write-and-open, and the voice wake phrase."""

import tempfile
from pathlib import Path

from leo.audit import AuditLog
from leo.config import load_config
from leo.memory import MemoryStore
from leo.models.base import ModelBackend, ToolCall
from leo.orchestrator import Orchestrator
from leo.tools import ToolRegistry
from leo.tools.file_ops import FileOpsTool
from leo.tools.open_file import OpenFileTool, parse_query
from leo.tools.permissions import Permissions
from leo.tools.write_document import WriteDocumentTool


class ScriptedBackend(ModelBackend):
    """Plays back one scripted response per model call; records what it was sent."""

    name = "scripted"
    supports_tools = True

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = []

    def available(self):
        return True

    def generate(self, messages, **opts):
        yield "plain chat reply"

    def generate_with_tools(self, messages, tools, **opts):
        self.calls.append([dict(m) for m in messages])
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        yield from step


def _orch(tmp: Path, perms: Permissions, tools, backend):
    return Orchestrator(load_config(), backend, MemoryStore(tmp / "m.db"),
                        registry=ToolRegistry(tools), permissions=perms, audit=AuditLog(tmp / "a.db"))


def _close(orch):
    orch.memory.close()
    orch.audit.close()


def _perms(tmp: Path, **fs) -> Permissions:
    data = {"filesystem": {"documents_dir": str(tmp / "docs"), **fs},
            "confirmation": {"require_for": ["delete", "move"]}}
    return Permissions(data, tmp)


def test_model_writes_document_then_summarizes():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        opened = []
        writer = WriteDocumentTool(_perms(tmp), opener=lambda app, p: opened.append(p))
        backend = ScriptedBackend([
            [ToolCall("write_document", {"filename": "love_letter.txt",
                                         "content": "```\nDear you,\nI love you.\n```"})],
            ["I wrote the letter and opened it in Notepad."],
        ])
        orch = _orch(tmp, _perms(tmp), [writer], backend)
        try:
            reply = orch.handle("draft a small love letter in notepad", "s")
            assert reply == "I wrote the letter and opened it in Notepad."
            path = tmp / "docs" / "love_letter.txt"
            assert path.read_text(encoding="utf-8") == "Dear you,\nI love you.\n"  # fences stripped
            assert opened == [path]
            tool_msg = backend.calls[1][-1]
            assert tool_msg["role"] == "tool" and "love_letter.txt" in tool_msg["content"]
            # A second letter never overwrites the first.
            backend.steps = [[ToolCall("write_document", {"filename": "love_letter.txt", "content": "v2"})],
                             ["Done."]]
            orch.handle("another one", "s")
            assert (tmp / "docs" / "love_letter (2).txt").exists()
        finally:
            _close(orch)


def test_model_call_needing_confirmation_is_parked_until_yes():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        root = tmp / "work"
        root.mkdir()
        (root / "old.txt").write_text("x")
        perms = _perms(tmp, allow_write=[str(root)])
        backend = ScriptedBackend([[ToolCall("file_operation",
                                             {"operation": "rename", "path": "old.txt", "destination": "new.txt"})]])
        orch = _orch(tmp, perms, [FileOpsTool(perms)], backend)
        try:
            ask = orch.handle("please give old.txt the name new.txt", "s")
            assert ask.startswith("Should I move") and (root / "old.txt").exists()
            done = orch.handle("yes", "s")
            assert "Moved" in done and (root / "new.txt").exists()
            assert len(backend.calls) == 1  # the yes/no is handled without the model
        finally:
            _close(orch)


def test_tool_call_written_as_text_is_recovered():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        opened = []
        writer = WriteDocumentTool(_perms(tmp), opener=lambda app, p: opened.append(p))
        backend = ScriptedBackend([
            ['{"name": "write_document", ', '"arguments": {"filename": "list.txt", "content": "milk"}}'],
            ["Saved your list."],
        ])
        orch = _orch(tmp, _perms(tmp), [writer], backend)
        try:
            assert orch.handle("jot down milk", "s") == "Saved your list."
            assert opened and opened[0].name == "list.txt"
        finally:
            _close(orch)


def test_bad_tool_call_is_reported_back_to_the_model():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        backend = ScriptedBackend([[ToolCall("write_document", {"filename": "x.txt"})],  # no content
                                   ["Sorry, I couldn't write that."]])
        orch = _orch(tmp, _perms(tmp), [WriteDocumentTool(_perms(tmp), opener=lambda a, p: None)], backend)
        try:
            assert orch.handle("write something", "s") == "Sorry, I couldn't write that."
            assert backend.calls[1][-1]["content"].startswith("Error:")
        finally:
            _close(orch)


def test_falls_back_to_plain_chat_when_model_cannot_use_tools():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        backend = ScriptedBackend([RuntimeError("Ollama returned 400: model does not support tools")])
        orch = _orch(tmp, _perms(tmp), [WriteDocumentTool(_perms(tmp))], backend)
        try:
            assert orch.handle("hello", "s") == "plain chat reply"
            assert orch.handle("hello again", "s") == "plain chat reply"  # doesn't retry tools
            assert len(backend.calls) == 1
        finally:
            _close(orch)


def test_write_document_refuses_runnable_types_and_paths():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        tool = WriteDocumentTool(_perms(tmp), opener=lambda a, p: None)
        bat = tool.args_for("write_document", {"filename": "evil.bat", "content": "del *"})
        assert tool.validate(bat) is not None
        sneaky = tool.args_for("write_document", {"filename": "../../outside.txt", "content": "hi"})
        assert tool.run(sneaky).ok
        assert (tmp / "docs" / "outside.txt").exists() and not (tmp.parent / "outside.txt").exists()
        assert tool.args_for("write_document", {"filename": "a.py", "content": "print(1)"}) is not None


def test_open_file_finds_best_match_and_never_opens_programs():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        (tmp / "docs").mkdir()
        (tmp / "docs" / "Resume 2026.pdf").write_text("x")
        (tmp / "docs" / "resume notes.txt").write_text("x")
        (tmp / "docs" / "resume.exe").write_text("x")
        opened = []
        tool = OpenFileTool(_perms(tmp, allow_read=[str(tmp / "docs")]), opener=opened.append)
        assert parse_query("my resume pdf") == ("resume", {".pdf"})
        res = tool.run({"query": "resume pdf"})
        assert res.ok and opened[-1].endswith("Resume 2026.pdf")
        assert all(not p.endswith(".exe") for p in res.data["others"])
        assert not tool.run({"query": str(tmp / "docs" / "resume.exe")}).ok
        assert not tool.run({"query": "quarterly taxes"}).ok
        assert tool.match("open the file budget.xlsx") == {"query": "budget.xlsx"}
        assert tool.match("open notepad") is None


def test_strip_wake_phrase():
    from leo.voice_pipecat import strip_wake_phrase
    phrases = ["hey leo", "leo"]
    assert strip_wake_phrase("Hey Leo, open notepad.", phrases) == "open notepad."
    assert strip_wake_phrase("hey, Leo! What time is it?", phrases) == "What time is it?"
    assert strip_wake_phrase("Leo open spotify", phrases) == "open spotify"
    assert strip_wake_phrase("Hey Leo.", phrases) == ""
    assert strip_wake_phrase("open chrome", phrases) == "open chrome"
