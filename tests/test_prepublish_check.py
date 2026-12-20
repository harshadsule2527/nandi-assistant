"""Tests for scripts/prepublish_check.py, run against throwaway git repos."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

_SPEC = importlib.util.spec_from_file_location(
    "prepublish_check", Path(__file__).resolve().parent.parent / "scripts" / "prepublish_check.py"
)
pc = importlib.util.module_from_spec(_SPEC)
sys.modules["prepublish_check"] = pc
_SPEC.loader.exec_module(pc)


# Built by concatenation so this file itself never contains a matching literal.
FAKE_KEY = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
FAKE_PATH = "C:" + "\\Users\\" + "someone\\Documents\\notes.txt"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo: Path, msg: str = "c") -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Test")  # local to the temp repo only
    _git(tmp_path, "config", "user.email", "test@example.com")
    (tmp_path / "README.md").write_text("hello\n")
    _commit(tmp_path, "init")
    return tmp_path


def _kinds(repo: Path) -> set[tuple[str, str]]:
    return {(f.kind, f.path) for f in pc.scan(repo)}


def test_clean_repo(repo, capsys):
    assert pc.scan(repo) == []
    assert pc.main(["--repo", str(repo)]) == 0


def test_secret_reported_and_exit_1(repo, capsys):
    (repo / "cfg.txt").write_text(f"key = {FAKE_KEY}\n")
    _commit(repo)
    assert ("secret:aws-key", "cfg.txt") in _kinds(repo)
    assert pc.main(["--repo", str(repo)]) == 1
    assert "Rotate" in capsys.readouterr().out


def test_personal_path(repo):
    (repo / "a.py").write_text(f"P = r'{FAKE_PATH}'\n")
    _commit(repo)
    assert ("personal-path", "a.py") in _kinds(repo)


def test_tracked_audio_file(repo):
    (repo / "clip.wav").write_bytes(b"RIFF....")
    _commit(repo)
    assert ("audio-file", "clip.wav") in _kinds(repo)


def test_todo_owner_in_license(repo):
    (repo / "LICENSE").write_text("Copyright TODO(owner)\n")
    _commit(repo)
    assert ("todo-owner", "LICENSE") in _kinds(repo)


def test_secret_only_in_history_still_reported(repo, capsys):
    (repo / "cfg.txt").write_text(f"key = {FAKE_KEY}\n")
    _commit(repo, "add")
    (repo / "cfg.txt").write_text("key = removed\n")
    _commit(repo, "remove")
    assert ("secret:aws-key", "cfg.txt") in _kinds(repo)
    assert pc.main(["--repo", str(repo)]) == 1
    assert "rotate" in capsys.readouterr().out.lower()


def test_excerpts_redacted_to_4_chars(repo):
    (repo / "cfg.txt").write_text(f"key = {FAKE_KEY}\n")
    _commit(repo)
    for f in pc.scan(repo):
        assert f.excerpt == FAKE_KEY[:4] + "..."
        assert FAKE_KEY[4:] not in f.excerpt


def test_git_unavailable_exit_2(repo, monkeypatch, capsys):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(pc.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("git")))
    assert pc.main(["--repo", str(repo)]) == 2


def test_allowlisted_path_skipped_others_not(repo):
    (repo / "nandi").mkdir()
    (repo / "nandi" / "redact.py").write_text(f"X = '{FAKE_KEY}'\n")
    (repo / "nandi" / "other.py").write_text(f"X = '{FAKE_KEY}'\n")
    _commit(repo)
    paths = {p for _, p in _kinds(repo)}
    assert "nandi/redact.py" not in paths
    assert "nandi/other.py" in paths


def test_ellipsis_password_is_placeholder(repo):
    # README.md:837 documents redaction with "`password = ...`;" in prose.
    (repo / "doc.md").write_text(
        "- settings like `password = ...`, `api_key: ...`, `DB_PASS=...`;\n"
        "pass: \u2026\n"
        "password = ....;\n"
    )
    (repo / "cfg.txt").write_text("password = hunter2real\n")
    _commit(repo)
    kinds = _kinds(repo)
    assert ("secret:password", "doc.md") not in kinds
    assert ("secret:password", "cfg.txt") in kinds
