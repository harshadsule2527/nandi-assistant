"""Exercise the private draft workflow through real dispatch with isolated local data."""

from contextlib import ExitStack, closing
import os
import sqlite3
from unittest.mock import Mock

import pytest

from nandi import app, privacy
from nandi.config import load_config
from nandi.models.failover import FailoverBackend
from nandi.models.mock_backend import MockBackend
from nandi.models.ollama_backend import OllamaBackend
from nandi.orchestrator.orchestrator import TurnInterrupted, VoiceTurn
from nandi.tools import document_drafts
from nandi.voice.loop import VoiceLoop


CREATE = "Create draft Minutes.md with text Order 3 kits."
ADD = "Append to draft minutes.md Review them on Friday."
DELETE = "Delete draft Minutes.md and all versions"
COMPOSE = "Draft document minutes.md about a kit delivery checklist"


@pytest.fixture
def build(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    cfg = load_config()
    cfg.data["models"]["default"] = "mock"
    cfg.data["memory"]["ltm"]["enabled"] = False
    (tmp_path / "config/permissions.toml").write_text("[confirmation]\nrequire_for=[]\n")
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model")))
    with ExitStack() as stack:
        yield lambda: stack.enter_context(closing(app.build_orchestrator(cfg)))


def approve(o, command):
    prompt = o.handle(command, "s")
    assert "Say yes or no" in prompt, prompt
    return o.handle("haan", "s")


def test_versions_restore_and_persistence(build, tmp_path):
    o = build()
    assert "Order 3 kits." in o.handle(CREATE, "s")
    assert o.memory.draft("s", "minutes.md") is None
    assert "version 1" in o.handle("yes", "s")
    assert "already exists" in o.handle(CREATE, "s")
    assert "version 2" in approve(o, ADD)
    assert "version 3" in approve(o, 'Edit draft Minutes.md replace "3 kits" with "7 kits"')
    assert "Order 7 kits.\nReview them on Friday." in o.handle("Read draft Minutes.md", "s")
    assert "version 4" in approve(o, "Undo last edit to draft minutes.md")
    assert "Order 3 kits.\nReview" in o.handle("Read draft Minutes.md", "s")
    assert "version 5" in approve(o, "Restore draft Minutes.md to version 1")
    assert "version 6" in approve(o, "Update draft Minutes.md with text Two lines.\nFinal line!")
    assert not (tmp_path / "data/documents/minutes.md").exists()
    o.close()
    o = build()
    assert "Two lines.\nFinal line!" in o.handle("read draft minutes.md", "s")
    assert "Order 7 kits." in o.handle("read draft minutes.md version 3", "s")
    history = o.handle("show draft history minutes.md", "s")
    assert "Version 5, restore" in history and "Version 4, undo" in history and "kits" not in history
    assert "minutes.md (v6)" in o.handle("mere drafts dikhao", "s")
    assert "No saved" in o.handle("list drafts", "other")
    assert "No such" in o.handle("read draft minutes.md", "other")
    assert not o.memory.recent("s", 100)
    assert all(row["args"] == "{}" and not row["message"] for row in o.audit.recent())


@pytest.mark.parametrize("answer", ["no", "yes then delete project A", "sure", "haan and open chrome"])
def test_approval_cannot_be_compounded(build, answer):
    o = build()
    assert "Say yes" in o.handle(CREATE, "s")
    assert "cancelled" in o.handle(answer, "s")
    assert not o.awaiting_answer("s") and not o.memory.draft_summary("s")


@pytest.mark.parametrize("filename", ["../outside.md", r"C:\file.txt", "nul.md", ".hidden.md", "name:stream.md",
                                      "shortcut.lnk", "code.py", "report.docx", "a.md.exe", "evil\nname.txt"])
def test_unsafe_names_never_reach_model_or_filesystem(build, filename):
    o = build()
    o.handle(f"Create document {filename} with text Open chrome", "s")
    assert not o.awaiting_answer("s")
    assert not o.memory.draft_summary("s") and not o.memory.recent("s", 10)


def test_secrets_ambiguous_edits_and_missing_versions(build):
    o = build()
    for text in ["my password is 471234", "a" * 4001, "hi\x00there"]:
        assert "characters" in o.handle("Create draft notes.md with text " + text, "s")
    approve(o, "Create draft notes.md with text Read and Read")
    for text in ['Edit draft notes.md replace "Read" with "Search"', "Restore draft notes.md version 5",
                 "Undo draft notes.md", "Append to draft notes.md my PIN is 5566", "delete draft notes.md"]:
        o.handle(text, "s")
        assert not o.awaiting_answer("s")
    assert o.memory.draft("s", "notes.md")["version"] == 1
    assert not o.memory.recent("s", 20)


def test_voice_keeps_literal_commands_private(build, capsys):
    o = build()
    listener, tts = Mock(), Mock()
    listener.listen.side_effect = ["Create draft log dot txt with text Remind me to call Aria at 5 pm.",
                                   "haan", "Read draft log dot txt"]
    loop = VoiceLoop(Mock(), listener, tts, o, "s")
    for _ in range(3):
        assert loop.run_once()
    assert "Aria" in str(tts.speak.call_args_list) and "Aria" not in capsys.readouterr().out
    assert all(r["tool"] == "documents" for r in o.audit.recent())
    assert not o.registry.resolve_call("documents", {"op": "draft"})
    assert not o.memory.recent("s", 20)


def test_concurrent_change_delete_and_recreate_invalidate_review(build):
    a, b = build(), build()
    approve(a, CREATE)
    for change in [ADD, DELETE]:
        assert "Say yes" in a.handle(ADD, "s")
        approve(b, change)
        if change == DELETE:
            approve(b, CREATE)
        assert "changed" in a.handle("yes", "s")
    assert len(a.memory.draft_summary("s", "minutes.md")) == 1
    a.confirm_timeout = 0
    assert "timed out" in approve(a, DELETE)
    assert a.memory.draft("s", "minutes.md")


def test_sqlite_verification_failure_rolls_back(build):
    o = build()
    approve(o, CREATE)
    with closing(sqlite3.connect(o.memory.db_path)) as db:
        db.execute("CREATE TRIGGER damage AFTER INSERT ON draft_versions BEGIN "
                   "UPDATE draft_versions SET body='corrupt' WHERE id=NEW.id; END")
        assert "couldn't verify" in approve(o, ADD)
    assert o.memory.draft("s", "minutes.md")["version"] == 1


def test_export_is_new_file_only_never_grants_access(build, tmp_path):
    o = build()
    root = tmp_path / "data/documents"
    approve(o, CREATE)
    approve(o, ADD)
    assert "Exported" in approve(o, "Export draft minutes.md as checklist.txt")
    out = root / "checklist.txt"
    assert out.read_bytes() == b"Order 3 kits.\nReview them on Friday."
    assert "already exists" in o.handle("Export draft minutes.md as checklist.txt", "s")
    assert not o.memory.document_access("s")[1]
    assert "Indexed" in approve(o, "Index document checklist.txt")
    assert "deleted" in approve(o, DELETE)
    assert not o.memory.draft_summary("s")
    assert "Order 3 kits" in o.handle("Read document checklist.txt", "s")
    assert out.exists()


def test_export_does_not_replace_a_file_appearing_at_publish(build, tmp_path, monkeypatch):
    o = build()
    approve(o, CREATE)
    method = "rename" if os.name == "nt" else "link"
    real = getattr(os, method)
    def competing_file(temp, dest):
        dest.write_text("Created independently")
        real(temp, dest)
    with monkeypatch.context() as m:
        m.setattr(document_drafts.os, method, competing_file)
        assert "Exported" not in approve(o, "Export draft minutes.md")
    root = tmp_path / "data/documents"
    assert (root / "minutes.md").read_text() == "Created independently"
    assert not list(root.glob(".draft-*"))


def test_copy_uses_approved_current_file_only(build, tmp_path):
    o = build()
    root = tmp_path / "data/documents"
    root.mkdir(exist_ok=True)
    src = root / "letter.md"
    src.write_text("Hello team.")
    command = "Copy document letter.md to draft notes.md"
    assert "Index" in o.handle(command, "s")
    approve(o, "Index document letter.md")
    assert "Say yes" in o.handle(command, "s")
    src.write_text("Hello again.")
    assert "changed" in o.handle("yes", "s")
    approve(o, "Reindex document letter.md")
    approve(o, command)
    approve(o, "Append to draft notes.md Welcome.")
    assert src.read_text() == "Hello again."
    assert "Welcome." in o.handle("Read draft notes.md", "s")


def test_compose_only_local_one_shot_with_exact_review(build, monkeypatch):
    o = build()
    assert "verified local" in o.handle(COMPOSE, "s")
    backend = OllamaBackend("http://127.0.0.1:11434", "synthetic")
    backend.generate = Mock(return_value=["Check quantities.\n", "Record shortages."])
    o.backend = FailoverBackend(backend, MockBackend(), up=True)
    o.memory.add_exchange("s", "Private chat", "Private response")
    monkeypatch.setattr(privacy, "active", lambda: True)
    turn = VoiceTurn()
    review = "".join(turn.stream(lambda: o.handle_stream(COMPOSE, "s")))
    assert turn.private_reply and "Check quantities.\nRecord shortages." in review
    assert not o.memory.draft_summary("s")
    assert "Saved" in o.handle("yes", "s")
    backend.generate.assert_called_once()
    assert "Private" not in str(backend.generate.call_args)
    assert "minutes.md" not in str(backend.generate.call_args)
    assert backend.generate.call_args.args[0][1].content == "a kit delivery checklist"
    assert len(o.memory.recent("s", 50)) == 2
    backend.model = "other:cloud"
    assert "verified local" in o.handle(COMPOSE.replace("minutes.md", "other.md"), "s")
    backend.generate.assert_called_once()


def test_interrupted_generation_cannot_be_saved(build, monkeypatch):
    o = build()
    backend = OllamaBackend("http://localhost:11434", "synthetic")
    monkeypatch.setattr(privacy, "active", lambda: True)
    backend.generate = Mock(return_value=["discard this"])
    o.backend = backend
    with pytest.raises(TurnInterrupted):
        list(o.handle_stream(COMPOSE, "s", cancelled=lambda: backend.generate.called))
    assert not o.awaiting_answer("s") and not o.memory.draft_summary("s")


def test_dictation_and_edit_reviews_only_speak_the_change(build):
    o = build()
    assert "Saved" in approve(o, "Draft notes dot txt banao, Aaj ka kaam.")
    prompt = o.handle("Draft notes dot txt mein jodo Doosra kaam.", "s")
    assert "Doosra kaam." in prompt and "Aaj" not in prompt
    assert "version 2" in o.handle("haan", "s")
    assert "Aaj ka kaam.\nDoosra kaam." in o.handle("Draft notes dot txt padho", "s")
    prompt = o.handle('Edit draft notes.txt replace "Doosra" with "Kal ka"', "s")
    assert "Kal ka" in prompt and "Aaj" not in prompt
    assert "version 3" in o.handle("yes", "s")
    approve(o, "Append to draft notes.txt Text the team.")
    assert "Kal ka kaam.\nText the team." in o.handle("Draft notes.txt dikhao", "s")


def test_revoking_source_during_copy_invalidates_approval(build, tmp_path):
    a, b = build(), build()
    root = tmp_path / "data/documents"
    root.mkdir(exist_ok=True)
    (root / "letter.md").write_text("Sample letter.")
    approve(a, "Index document letter.md")
    assert "Say yes" in a.handle("Copy document letter.md to draft notes.md", "s")
    assert "revoked" in approve(b, "Forget document letter.md")
    assert "changed" in a.handle("yes", "s")
    assert not a.memory.draft_summary("s")


def test_export_rechecks_folder_after_review(build, tmp_path, monkeypatch):
    o = build()
    approve(o, CREATE)
    assert "Say yes" in o.handle("Export draft minutes.md", "s")
    monkeypatch.setattr(document_drafts, "_plain", lambda info: False)
    assert "without links" in o.handle("yes", "s")
    assert not (tmp_path / "data/documents/minutes.md").exists()


@pytest.mark.parametrize("output", [["x" * 4001], [None], ["unsafe\x00text"], RuntimeError("internal error")])
def test_failed_generation_cannot_be_approved(build, monkeypatch, output):
    o = build()
    backend = OllamaBackend("http://localhost:11434", "synthetic")
    monkeypatch.setattr(privacy, "active", lambda: True)
    backend.generate = Mock(side_effect=output) if isinstance(output, Exception) else Mock(return_value=output)
    o.backend = FailoverBackend(backend, MockBackend(), up=True)
    result = o.handle(COMPOSE, "s")
    assert "internal error" not in result and "Say yes" not in result
    backend.generate.assert_called_once()
    assert not o.awaiting_answer("s") and not o.memory.draft_summary("s")
