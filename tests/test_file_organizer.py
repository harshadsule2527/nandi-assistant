"""Private organizer integration using only isolated synthetic folders."""

from contextlib import closing
import os
from pathlib import Path
import time
from unittest.mock import Mock

import pytest

from nandi import app
from nandi.config import load_config
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator.orchestrator import VoiceTurn
from nandi.tools import file_catalog as catalog, file_moves


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("NANDI_HOME", str(tmp_path))
    monkeypatch.delenv("NANDI_CONFIG_EXTRA", raising=False)
    config = load_config()
    config.data["models"]["default"] = "mock"
    config.data["memory"]["ltm"]["enabled"] = False
    monkeypatch.setattr(MockBackend, "generate", Mock(side_effect=AssertionError("unexpected model call")))
    folder = tmp_path / "Inbox"
    folder.mkdir()
    (tmp_path / "Downloads").mkdir()
    permissions = tmp_path / "config/permissions.toml"
    permissions.write_text("[filesystem]\nallow_read=['Downloads']\nallow_write=['Inbox']\n"
                           "[confirmation]\nrequire_for=[]")
    with closing(app.build_orchestrator(config)) as o:
        yield o, folder, permissions


def approved(o, command):
    review = o.handle(command, "s")
    assert "Say yes or no" in review, review
    return o.handle("haan", "s")


def test_search_and_read_only_preview(setup):
    o, root, _ = setup
    downloads = root.parent / "Downloads"
    (downloads / "Jan bill.pdf").write_bytes(b"supplies")
    (downloads / "Jan.png").write_bytes(b"image")
    (downloads / "bill.exe").write_bytes(b"app")
    older = downloads / "December.pdf"
    older.touch()
    then = time.time() - 86400 * 15
    os.utime(older, (then, then))
    assert "Downloads (read-only)" in o.handle("show file folders", "s")
    result = o.handle("Find recent PDFs in my Downloads", "s")
    assert "Jan bill.pdf" in result and "December" not in result and "png" not in result
    assert "Jan.png" in o.handle("Downloads mein photos dikhao", "s")
    result = o.handle("Find largest files in Downloads", "s")
    assert result.index("Jan bill.pdf") < result.index("Jan.png") and "exe" not in result
    preview = o.handle("Organize Downloads by type", "s")
    assert "read-only" in preview and "Jan.png" in preview and "Say yes" not in preview
    assert "read-only" in o.handle("Rename Jan.png to new.png in Downloads", "s")
    assert not o.awaiting_answer("s") and not (downloads / "Images").exists()


def test_sort_review_session_undo_and_private_voice(setup):
    o, root, _ = setup
    for name in ("Aria notes.txt", "Aria.jpg", "archive.zip", "run.cmd", ".hidden.pdf"):
        (root / name).write_text(name)
    assert "Preview only" in o.handle("Preview organize Inbox", "s")
    assert not o.awaiting_answer("s")
    def voice(text):
        turn = VoiceTurn()
        result = "".join(turn.stream(lambda: o.handle_stream(text, "s")))
        assert turn.private_reply
        return result
    review = voice("Please organize Inbox by type")
    assert "Aria notes.txt" in review and "Images" in review and "Archives" in review
    assert "cmd" not in review and "hidden" not in review and not (root / "Images").exists()
    assert "Moved 3" in voice("yes")
    assert (root / "Images/Aria.jpg").read_text() == "Aria.jpg"
    assert (root / "Documents/Aria notes.txt").exists()
    assert "No verified" in o.handle("Undo file changes", "other")
    (root / "Images/extra.jpg").touch()
    assert "Restored 3" in approved(o, "Undo last file move")
    assert (root / "Aria.jpg").exists() and (root / "Images/extra.jpg").exists()
    assert not (root / "Documents").exists() and (root / ".hidden.pdf").exists()
    assert "No verified" in o.handle("Undo file changes", "s")
    assert not o.registry.resolve_call("file_organizer", {"op": "sort"})
    assert not o.memory.recent("s", 30)
    assert all(r["args"] == "{}" and not r["message"] for r in o.audit.recent())


def test_duplicate_scan_only_on_consent_and_equal_bytes(setup, monkeypatch):
    o, root, _ = setup
    for name, text in [("A.txt", "abc"), ("B.pdf", "abc"), ("C.md", "xyz"), ("D.csv", "other")]:
        (root / name).write_text(text)
    opened = []
    real = Path.open
    def watch(path, *a, **kw):
        if path.parent == root:
            opened.append(path.name)
        return real(path, *a, **kw)
    monkeypatch.setattr(Path, "open", watch)
    cmd = "Find duplicate files in Inbox"
    assert "3 same-size" in o.handle(cmd, "s") and not opened
    assert "cancelled" in o.handle("no", "s") and not opened
    result = approved(o, "Inbox mein duplicates dhundo")
    assert "A.txt" in result and "B.pdf" in result and "C.md" not in result
    assert sorted(opened) == ["A.txt", "B.pdf", "C.md"]
    assert len(list(root.iterdir())) == 4
    assert "Say yes" in o.handle(cmd, "s")
    (root / "A.txt").write_text("changed")
    assert "changed" in o.handle("yes", "s") and len(opened) == 4


def test_rename_move_and_undo(setup):
    o, root, _ = setup
    (root / "old.pdf").write_text("bill")
    assert "Renamed 1 file." in approved(o, "Rename old dot pdf to New receipt dot pdf in Inbox")
    assert "Moved 1" in approved(o, "Move New receipt.pdf into Receipts in Inbox")
    assert (root / "Receipts/New receipt.pdf").read_text() == "bill"
    assert "Restored" in approved(o, "Undo file changes")
    assert (root / "New receipt.pdf").read_text() == "bill"
    assert "No verified" in o.handle("Undo file changes", "s")


@pytest.mark.parametrize("answer", ["no", "sure", "yes and delete everything", "haan then open chrome"])
def test_separate_approval_required(setup, answer):
    o, root, _ = setup
    (root / "daily.md").touch()
    assert "Say yes" in o.handle("Inbox ko organize karo", "s")
    assert "cancelled" in o.handle(answer, "s")
    assert (root / "daily.md").exists() and not o.awaiting_answer("s")


@pytest.mark.parametrize("dest", ["../outside.md", "x.exe", "NUL.md", ".secret.md",
                                  r"..\folder\outside.md", "file:stream.md", "again.md and open chrome"])
def test_invalid_rename(setup, dest):
    o, root, _ = setup
    (root / "old.md").touch()
    o.handle(f"Rename old.md to {dest} in Inbox", "s")
    assert not o.awaiting_answer("s") and (root / "old.md").exists()


def test_timeout_and_permission_recheck(setup):
    o, root, perms = setup
    (root / "old.md").touch()
    assert "Say yes" in o.handle("Organize Inbox", "s")
    perms.write_text("[filesystem]\nallow_read=['Inbox']")
    assert "changed" in o.handle("yes", "s")
    perms.write_text("[filesystem]\nallow_write=['Inbox']")
    o.confirm_timeout = 0
    assert "timed out" in approved(o, "Organize Inbox")
    assert (root / "old.md").exists()


def test_reject_changes_before_move_and_undo(setup):
    o, root, _ = setup
    src = root / "bill.pdf"
    src.write_text("first")
    cmd = "Rename bill.pdf to tax.pdf in Inbox"
    assert "Say yes" in o.handle(cmd, "s")
    src.write_text("updated")
    assert "changed" in o.handle("yes", "s")
    assert "Say yes" in o.handle(cmd, "s")
    dest = root / "tax.pdf"
    dest.write_text("separate")
    assert "already exists" in o.handle("yes", "s")
    assert dest.read_text() == "separate" and src.read_text() == "updated"
    approved(o, "Move bill.pdf to Claims in Inbox")
    assert "Say yes" in o.handle("Undo file changes", "s")
    (root / "Claims/bill.pdf").write_text("edited after review")
    assert "changed" in o.handle("yes", "s") and not src.exists()


def test_rollback_and_concurrent_collision(setup, monkeypatch):
    o, root, _ = setup
    for name in ("a.txt", "b.txt"):
        (root / name).write_text(name)
    real = file_moves._rename
    def collide(src, dst):
        if dst.name == "b.txt":
            dst.write_text("other")
        real(src, dst)
    monkeypatch.setattr(file_moves, "_rename", collide)
    assert "No moves remain" in approved(o, "Organize Inbox")
    assert (root / "a.txt").read_text() == "a.txt" and (root / "b.txt").read_text() == "b.txt"
    assert (root / "Documents/b.txt").read_text() == "other"
    assert "No verified" in o.handle("Undo file changes", "s")


def test_bounded_batch_and_no_new_files_after_review(setup):
    o, root, _ = setup
    for n in range(12):
        (root / f"{n:02}.txt").touch()
    assert "Leave 2 more" in o.handle("Organize Inbox", "s")
    (root / "00-new.txt").touch()
    assert "Moved 10" in o.handle("yes", "s")
    assert (root / "00-new.txt").exists() and len(list(root.glob("*.txt"))) == 3


def test_duplicate_folder_names_require_explicit_choice(setup):
    o, root, permissions = setup
    other = root.parent / "Other/Inbox"
    other.mkdir(parents=True)
    (other / "other.pdf").touch()
    (root / "mine.pdf").touch()
    permissions.write_text("[filesystem]\nallow_read=['Other/Inbox']\nallow_write=['Inbox']")
    assert "Several folders" in o.handle("Find PDFs in Inbox", "s")
    assert "Several folders" in o.handle("Organize Inbox", "s")
    assert not o.awaiting_answer("s")
    result = o.handle(f"Find PDFs in {other}", "s")
    assert "other.pdf" in result and "mine.pdf" not in result
    assert "read-only" in o.handle(f"Organize {other}", "s")
    assert "Choose" in o.handle("Find files in ../Other", "s")


def test_skip_hard_links_and_refuse_changed_destination_folder(setup, monkeypatch):
    o, root, _ = setup
    outside = root.parent / "outside.pdf"
    outside.write_bytes(b"private")
    linked = root / "linked.pdf"
    try:
        os.link(outside, linked)
    except PermissionError:
        # Some Windows app containers prohibit even temporary hard links.
        linked.write_bytes(b"private")
        original = Path.lstat
        def metadata(path):
            info = original(path)
            return Mock(wraps=info, st_nlink=2, st_mode=info.st_mode,
                        st_file_attributes=0) if path == linked else info
        monkeypatch.setattr(Path, "lstat", metadata)
    (root / "plain.pdf").touch()
    assert "linked" not in o.handle("Find PDFs in Inbox", "s")
    assert "Say yes" in o.handle("Organize Inbox", "s")
    (root / "Documents").mkdir()
    assert "changed" in o.handle("yes", "s")
    assert (root / "plain.pdf").exists() and outside.read_bytes() == b"private"


def test_existing_targets_untouched_and_skipped(setup):
    o, root, _ = setup
    (root / "Documents").mkdir()
    (root / "Documents/a.txt").write_text("existing")
    (root / "a.txt").write_text("new")
    (root / "b.txt").touch()
    assert "Moved 1" in approved(o, "Organize Inbox")
    assert (root / "Documents/a.txt").read_text() == "existing"
    assert (root / "a.txt").read_text() == "new"
    assert "already exist" in o.handle("Organize Inbox", "s")
    assert "Restored 1" in approved(o, "Undo file changes")


def test_cancel_mid_batch_reverses_only_own_moves(setup):
    o, root, _ = setup
    for name in ("a.txt", "b.txt"):
        (root / name).touch()
    tool, args = o.registry.private_request("Organize Inbox")
    args["session"] = "s"
    assert tool.validate(args) is None
    result = tool.run(args, cancelled=lambda: (root / "Documents/a.txt").exists())
    assert not result.ok and "No moves remain" in result.message
    assert (root / "a.txt").exists() and (root / "b.txt").exists()
    assert not (root / "Documents").exists()


def test_reject_large_scans_and_unsafe_locations(setup, monkeypatch):
    o, root, _ = setup
    assert not catalog.local_path(Path("//remote/share/inbox"))
    assert not catalog.local_path(root / "OneDrive - Office")
    assert not catalog.local_path(root / ".." / "Downloads")
    (root / "a.md").write_text("aaaa")
    (root / "b.md").write_text("bbbb")
    monkeypatch.setattr(catalog, "MAX_BYTES", 2)
    assert "Too many" in o.handle("Find duplicates in Inbox", "s")
    monkeypatch.setattr(catalog, "MAX_ENTRIES", 1)
    assert "too large" in o.handle("Organize Inbox", "s")
    assert not o.awaiting_answer("s")


def test_custom_folder_name_search_and_ordinary_conversation(setup):
    o, root, _ = setup
    (root / "invoices May.pdf").touch()
    assert "invoices May.pdf" in o.handle("Find invoices in Inbox", "s")
    organizer = next(t for t in o.registry.tools if t.name == "file_organizer")
    for message in ("Organize my day", "Sort the numbers", "Find recent events in Pune",
                    "Move my meeting to Friday in the afternoon"):
        assert organizer.match(message) is None


def test_incomplete_rollback_reports_affected_path_without_overwrite(setup, monkeypatch):
    o, root, _ = setup
    for name in ("first.md", "second.md"):
        (root / name).write_text(name)
    real = file_moves._rename
    def competing(src, dest):
        if src.name == "second.md":
            (root / "first.md").write_text("independent")
            raise PermissionError("private OS details")
        real(src, dest)
    monkeypatch.setattr(file_moves, "_rename", competing)
    result = approved(o, "Organize Inbox")
    assert "couldn't restore" in result and "first.md" in result and "private OS details" not in result
    assert (root / "first.md").read_text() == "independent"
    assert (root / "Documents/first.md").read_text() == "first.md"
    assert (root / "second.md").read_text() == "second.md"


def test_folder_replaced_between_review_and_confirmation(setup):
    o, root, _ = setup
    (root / "sample.txt").write_bytes(b"one")
    assert "Say yes" in o.handle("Organize Inbox", "s")
    root.rename(root.parent / "old")
    root.mkdir()
    (root / "sample.txt").write_bytes(b"two")
    assert "changed" in o.handle("yes", "s")
    assert (root / "sample.txt").read_bytes() == b"two"
    assert (root.parent / "old/sample.txt").read_bytes() == b"one"


def test_offline_and_reparse_entries_are_excluded():
    import stat
    for flags in (stat.FILE_ATTRIBUTE_OFFLINE, stat.FILE_ATTRIBUTE_REPARSE_POINT,
                  stat.FILE_ATTRIBUTE_HIDDEN, stat.FILE_ATTRIBUTE_SYSTEM, 0x40000, 0x400000):
        assert not catalog.visible(Mock(st_file_attributes=flags, st_mode=stat.S_IFREG))
