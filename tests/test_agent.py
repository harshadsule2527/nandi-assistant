"""Tests for model-driven tool calling, file open, write-and-open, and the voice wake phrase."""

import tempfile
from pathlib import Path

from nandi.audit import AuditLog
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.base import ModelBackend, ToolCall
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.file_ops import FileOpsTool
from nandi.tools.open_file import OpenFileTool, parse_query
from nandi.tools.permissions import Permissions
from nandi.tools.write_document import WriteDocumentTool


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


def test_empty_agent_retries_once_then_reports_failure(tmp_path):
    backend = ScriptedBackend([[], ["  "]])
    orch = _orch(tmp_path, _perms(tmp_path), [WriteDocumentTool(_perms(tmp_path))], backend)
    try:
        reply = orch.handle("draft a letter and save it", "s")
        assert reply.strip() and len(backend.calls) == 2
        assert orch.memory.recent("s", 2)[-1].content == reply
        assert not orch.audit.recent()
    finally:
        orch.close()


def test_blank_plain_chat_never_saves_an_unanswered_request(tmp_path):
    backend = ScriptedBackend([])
    backend.supports_tools = False
    backend.generate = lambda *a, **kw: iter([" ", ""])
    orch = _orch(tmp_path, _perms(tmp_path), [], backend)
    try:
        reply = orch.handle("hello", "s")
        assert reply and orch.memory.recent("s", 2)[-1].content == reply
    finally:
        orch.close()


def test_file_choice_expiry_does_not_open_anything(tmp_path):
    for sub in ("A", "B"):
        (tmp_path / sub).mkdir()
        (tmp_path / sub / "report.pdf").touch()
    opened = []
    perms = _perms(tmp_path, allow_read=[str(tmp_path)])
    tool = OpenFileTool(perms, opener=opened.append)
    orch = _orch(tmp_path, perms, [tool], ScriptedBackend([]))
    try:
        orch.confirm_timeout = -1
        assert "Which one" in orch.handle("open report.pdf", "s")
        assert "expired" in orch.handle("the first one", "s")
        assert not opened
    finally:
        orch.close()


def test_empty_response_after_write_reports_result_without_repeating(tmp_path):
    opened = []
    writer = WriteDocumentTool(_perms(tmp_path), opener=lambda app, p: opened.append(p))
    backend = ScriptedBackend([[], [ToolCall("write_document", {"filename": "doc.txt", "content": "abc"})], []])
    orch = _orch(tmp_path, _perms(tmp_path), [writer], backend)
    try:
        assert "doc.txt" in orch.handle("draft a letter and save it", "s")
        assert len(opened) == len(orch.audit.recent()) == 1
        assert len(backend.calls) == 3
    finally:
        orch.close()


def test_editor_failure_after_save_does_not_repeat_the_write(tmp_path):
    def unavailable(*_):
        raise OSError("editor unavailable")

    writer = WriteDocumentTool(_perms(tmp_path), opener=unavailable)
    call = ToolCall("write_document", {"filename": "draft.txt", "content": "Hello"})
    backend = ScriptedBackend([[call], []])
    orch = _orch(tmp_path, _perms(tmp_path), [writer], backend)
    try:
        reply = orch.handle("draft a note and save it", "s")
        assert "saved draft.txt" in reply and "couldn't open" in reply
        assert [p.name for p in (tmp_path / "docs").iterdir()] == ["draft.txt"]
        assert len(orch.audit.recent()) == 1
    finally:
        orch.close()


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


# -- an interrupted turn runs no action --------------------------------------------------

class _InterruptedWhileThinking(ScriptedBackend):
    """You talk over Nandi while the model is choosing a tool: the flag flips mid-call."""

    def __init__(self, steps, stop):
        super().__init__(steps)
        self.stop = stop

    def generate_with_tools(self, messages, tools, **opts):
        self.stop.set()
        yield from super().generate_with_tools(messages, tools, **opts)


def _audit_rows(orch):
    return [(r["tool"], r["status"], r["message"]) for r in orch.audit.recent()]


def test_an_interrupted_turn_does_not_run_the_tool_the_model_chose():
    # Live log, 2026-12-11: "I would give him back." (the TV) was interrupted at 55.85 s and
    # write_document still ran at 56.42 s, opening a note in Notepad.
    import threading

    import pytest

    from nandi.orchestrator import TurnInterrupted

    with tempfile.TemporaryDirectory() as d:
        tmp, opened, stop = Path(d), [], threading.Event()
        writer = WriteDocumentTool(_perms(tmp), opener=lambda app, p: opened.append(p))
        backend = _InterruptedWhileThinking(
            [[ToolCall("write_document", {"filename": "note.txt", "content": "hi"})]], stop)
        orch = _orch(tmp, _perms(tmp), [writer], backend)
        try:
            with pytest.raises(TurnInterrupted):
                list(orch.handle_stream("I would give him back.", "s", cancelled=stop.is_set))
            assert not opened and not (tmp / "docs" / "note.txt").exists()
            assert _audit_rows(orch) == [("write_document", "cancelled",
                                          "interrupted before it ran")]
            assert len(backend.calls) == 1          # no further model step either
            assert orch.memory.recent("s", 10) == []  # nothing was said, nothing saved
        finally:
            _close(orch)


def test_an_interrupted_turn_does_not_ask_should_i():
    import threading

    import pytest

    from nandi.orchestrator import TurnInterrupted

    with tempfile.TemporaryDirectory() as d:
        tmp, stop = Path(d), threading.Event()
        root = tmp / "work"
        root.mkdir()
        (root / "old.txt").write_text("x")
        perms = _perms(tmp, allow_write=[str(root)])
        backend = _InterruptedWhileThinking([[ToolCall(
            "file_operation", {"operation": "delete", "path": "old.txt"})]], stop)
        orch = _orch(tmp, perms, [FileOpsTool(perms)], backend)
        try:
            with pytest.raises(TurnInterrupted):
                list(orch.handle_stream("get rid of that old text file", "s",
                                        cancelled=stop.is_set))
            assert "s" not in orch._pending             # no question left waiting for a "yeah"
            assert (root / "old.txt").exists()
            assert _audit_rows(orch) == [("file_ops", "cancelled", "interrupted before it ran")]
        finally:
            _close(orch)


def test_an_interrupted_yes_does_not_confirm():
    import threading

    import pytest

    from nandi.orchestrator import TurnInterrupted

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        root = tmp / "work"
        root.mkdir()
        (root / "old.txt").write_text("x")
        perms = _perms(tmp, allow_write=[str(root)])
        backend = ScriptedBackend([[ToolCall(
            "file_operation", {"operation": "rename", "path": "old.txt", "destination": "new.txt"})]])
        orch = _orch(tmp, perms, [FileOpsTool(perms)], backend)
        try:
            assert orch.handle("rename old.txt to new.txt", "s").startswith("Should I move")
            stop = threading.Event()
            stop.set()                                  # the "yeah" was talked over
            with pytest.raises(TurnInterrupted):
                list(orch.handle_stream("yeah", "s", cancelled=stop.is_set))
            assert (root / "old.txt").exists() and not (root / "new.txt").exists()
            assert "s" not in orch._pending
            assert _audit_rows(orch)[0] == ("file_ops", "cancelled", "interrupted before it ran")
        finally:
            _close(orch)


def test_a_turn_nobody_interrupts_runs_as_before():
    import threading

    with tempfile.TemporaryDirectory() as d:
        tmp, opened = Path(d), []
        writer = WriteDocumentTool(_perms(tmp), opener=lambda app, p: opened.append(p))
        backend = ScriptedBackend([
            [ToolCall("write_document", {"filename": "n.txt", "content": "hi"})], ["Done."]])
        orch = _orch(tmp, _perms(tmp), [writer], backend)
        try:
            stop = threading.Event()
            assert "".join(orch.handle_stream("note hi", "s", cancelled=stop.is_set)) == "Done."
            assert len(opened) == 1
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
    from nandi.voice_pipecat import strip_wake_phrase
    phrases = ["hey nandi", "nandi"]
    assert strip_wake_phrase("Hey Nandi, open notepad.", phrases) == "open notepad."
    assert strip_wake_phrase("hey, Nandi! What time is it?", phrases) == "What time is it?"
    assert strip_wake_phrase("Nandi open spotify", phrases) == "open spotify"
    assert strip_wake_phrase("Hey Nandi.", phrases) == ""
    assert strip_wake_phrase("open chrome", phrases) == "open chrome"


def test_file_choice_keeps_scope_and_rechecks_paths(tmp_path):
    from nandi.tools.file_lookup import FileLookupTool

    docs = tmp_path / "Documents"
    for sub in ("A", "B"):
        (docs / sub).mkdir(parents=True)
        (docs / sub / "resume.pdf").touch()
    opened = []
    perms = _perms(tmp_path, allow_read=[str(docs)])
    lookup = FileLookupTool(perms)
    tool = OpenFileTool(perms, opener=opened.append)
    orch = _orch(tmp_path, perms, [lookup, tool], ScriptedBackend([]))
    try:
        assert "Found 2" in orch.handle("find my resume", "s")
        assert "Found 2" in orch.handle("find my resume.", "s")
        (docs / "downloads.pdf").touch()
        assert "available" in orch.handle("open my downloads folder", "s")
        for verb in ("find", "open the file"):
            assert "available" in orch.handle(f"{verb} resume in Downloads", "s")
        assert "separately" in orch.handle("open the file resume.pdf and then open Calculator", "s")
        assert "Which one" in orch.handle("open the file resume.pdf", "s")
        assert not opened and not orch.awaiting_answer("other")
        assert "Opening" in orch.handle("the one in B", "s")
        assert opened == [str((docs / "B/resume.pdf").resolve())]
        assert "Which one" in orch.handle("open the file resume.pdf", "s")
        (docs / "B/resume.pdf").unlink()
        assert "no longer" in orch.handle("the one in B", "s")
        assert len(opened) == 1
    finally:
        orch.close()


# -- false-claim guard: the model must not say it acted without calling a tool --

def _claim_orch(tmp, steps, opened):
    writer = WriteDocumentTool(_perms(tmp), opener=lambda app, p: opened.append(p))
    backend = ScriptedBackend(steps)
    return _orch(tmp, _perms(tmp), [writer], backend), backend


def test_false_claim_is_not_spoken_and_the_retry_runs_the_tool():
    with tempfile.TemporaryDirectory() as d:
        tmp, opened = Path(d), []
        orch, backend = _claim_orch(tmp, [
            ["Notepad is ", "opening now."],                                   # claim, no tool call
            [ToolCall("write_document", {"filename": "n.txt", "content": "hi"})],
            ["I wrote the note and opened it."],
        ], opened)
        try:
            chunks = list(orch.handle_stream("put hi in a note for me", "s"))
            assert "".join(chunks) == "I wrote the note and opened it."
            assert len(opened) == 1
            retry = backend.calls[1]  # no earlier conversation here: system + this request
            assert [m["role"] for m in retry] == ["system", "user"]
            assert "must call the matching tool" in retry[0]["content"]
            history = [m.content for m in orch.memory.recent("s", 10)]
            assert history == ["put hi in a note for me", "I wrote the note and opened it."]
        finally:
            _close(orch)


def test_claim_retry_keeps_the_conversation_but_not_past_claims():
    # Live session: "Open kiddo" -> no such app; "Kiro Kiro Kiro Kiro" was retried with no
    # history, so the model had no idea an app was wanted and answered "you're repeating Kiro".
    with tempfile.TemporaryDirectory() as d:
        tmp, opened = Path(d), []
        orch, backend = _claim_orch(tmp, [
            ["Opening Kiro now."],                                             # claim, no tool call
            [ToolCall("write_document", {"filename": "k.txt", "content": "Kiro"})],
            ["Done."],
        ], opened)
        try:
            orch.memory.add("s", "user", "put my todo in a note")
            orch.memory.add("s", "assistant", "I've written your todo note.")  # said, no tool behind it
            orch.memory.add("s", "user", "open kiddo")
            orch.memory.add("s", "assistant", "There's no app named kiddo on this PC.")
            list(orch.handle_stream("Kiro Kiro Kiro Kiro", "s"))
            retry = [(m["role"], m["content"]) for m in backend.calls[1]]
            assert retry[1:] == [("user", "put my todo in a note"),
                                 ("user", "open kiddo"),
                                 ("assistant", "There's no app named kiddo on this PC."),
                                 ("user", "Kiro Kiro Kiro Kiro")]
            assert "must call the matching tool" in retry[0][1]
        finally:
            _close(orch)


def test_repeated_false_claim_becomes_an_honest_failure():
    with tempfile.TemporaryDirectory() as d:
        tmp, opened = Path(d), []
        orch, backend = _claim_orch(tmp, [["Sure, let's open Notepad."], ["I've opened Notepad for you."]], opened)
        try:
            reply = orch.handle("get notepad up", "s")
            assert reply == "Sorry, I didn't manage to do that. Please ask me again."
            assert opened == [] and len(backend.calls) == 2
        finally:
            _close(orch)


def test_ordinary_answers_are_not_treated_as_claims():
    from nandi.orchestrator.orchestrator import _claims_action

    for claim in ["Notepad is opening now.", "Sure, let's open Notepad.", "Opening Notepad.",
                  "Your reminder to drink water in two minutes has been set.",
                  "Got it - I'll remember that.", "I've set a reminder for 5 pm.",
                  "Okay, launching Spotify now.", "Notepad is open on your screen now."]:
        assert _claims_action(claim), claim
    for answer in ["Tokyo is the capital of Japan.", "You're welcome!",
                   "I can open files and folders, set reminders, write notes, and more.",
                   "Opening a file means loading it from disk.",
                   "A reminder is a note that fires at a set time.",
                   "Which file would you like me to open?", "Do you want me to set a reminder?"]:
        assert not _claims_action(answer), answer

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        long_answer = ["The capital of Japan is Tokyo, ", "a city of about fourteen million people ",
                       "on the island of Honshu. ", "It has been the capital since 1869."]
        orch, backend = _claim_orch(tmp, [long_answer], [])
        try:
            assert "".join(orch.handle_stream("capital of japan?", "s")) == "".join(long_answer)
            assert len(backend.calls) == 1
        finally:
            _close(orch)


def test_each_checked_sentence_is_spoken_without_waiting_for_more():
    # The start of a reply used to be held until 80 characters had arrived, so "Sure." waited
    # for most of the next sentence before Nandi said anything.
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        produced = []

        def tokens():
            for t in ["Sure", ".", " Tokyo", " is the capital", " of Japan", ".", " It is", " big."]:
                produced.append(t)
                yield t

        orch, backend = _claim_orch(tmp, [tokens()], [])
        try:
            stream = orch.handle_stream("capital of japan?", "s")
            assert next(stream) == "Sure. "
            # Only as far as the 12 characters that tell prose from a written-out tool call.
            assert produced == ["Sure", ".", " Tokyo", " is the capital"]
            assert "".join(stream) == "Tokyo is the capital of Japan. It is big."
        finally:
            _close(orch)


def test_a_claim_in_a_later_sentence_is_still_caught():
    with tempfile.TemporaryDirectory() as d:
        tmp, opened = Path(d), []
        orch, backend = _claim_orch(tmp, [
            ["Sure", ". ", "I've opened", " Notepad for you."],               # claim, no tool call
            [ToolCall("write_document", {"filename": "n.txt", "content": "hi"})],
            ["I wrote the note and opened it."],
        ], opened)
        try:
            chunks = list(orch.handle_stream("put hi in a note", "s"))
            assert "".join(chunks) == "Sure. I wrote the note and opened it."
            assert "I've opened" not in "".join(chunks) and len(opened) == 1
        finally:
            _close(orch)


def test_split_sentences():
    from nandi.orchestrator.orchestrator import _split_sentences

    assert _split_sentences("Sure. Tok") == ("Sure. ", "Tok")
    assert _split_sentences("Sure.") == ("", "Sure.")            # might be "3.5": wait for more
    assert _split_sentences('He said "hi!" Then') == ('He said "hi!" ', "Then")
    assert _split_sentences("A list:\n- one") == ("A list:\n", "- one")
    assert _split_sentences("It costs 3.50 dollars") == ("", "It costs 3.50 dollars")
