"""Tests for the coding agent (Aider driven in an isolated git worktree).

Uses a real temporary git repo and a fake Aider runner, so it runs offline.
"""

import subprocess
import tempfile
from pathlib import Path

from nandi.audit import AuditLog
from nandi.config import load_config
from nandi.memory import MemoryStore
from nandi.models.mock_backend import MockBackend
from nandi.orchestrator import Orchestrator
from nandi.tools import ToolRegistry
from nandi.tools.coding_agent import CodingAgentTool
from nandi.tools.permissions import Permissions


def test_portable_repo_command(tmp_path):
    root = tmp_path / "Nandi home"
    repo = {"path": ".", "test_cmd": '"{root}/.venv/Scripts/python.exe" -m pytest'}
    perms = Permissions({"coding": {"repos": {"nandi": repo}}}, root)
    entry = perms.coding_repos()["nandi"]
    assert entry["path"] == root
    assert entry["test_cmd"] == f'"{root.as_posix()}/.venv/Scripts/python.exe" -m pytest'

_GIT_ID = ["-c", "user.name=Test", "-c", "user.email=test@example.com"]


def _git(cwd, *args):
    return subprocess.run(["git", *_GIT_ID, *args], cwd=str(cwd), check=True,
                          capture_output=True, text=True).stdout


def _repo(tmp: Path) -> Path:
    repo = tmp / "proj"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _editing_runner(calls):
    """Fake Aider: records the command, edits a file and commits, like Aider does."""
    def run(cmd, cwd, env, timeout):
        calls.append((cmd, cwd))
        (cwd / "app.py").write_text("print('hello')\n", encoding="utf-8")
        _git(cwd, "commit", "-q", "-am", "feat: friendlier greeting")
        return 0, "Applied edit to app.py"
    return run


def _tool(tmp, repo, runner, test_cmd="python -m pytest -q", results=None):
    perms = Permissions({
        "coding": {"repos": {"proj": {"path": str(repo), "test_cmd": test_cmd}}},
        "confirmation": {"require_for": ["code_change"]},
    }, tmp)
    sink = (lambda title, text, spoken=None: results.append(text)) if results is not None else None
    tool = CodingAgentTool(perms, model="ollama_chat/test", worktree_dir=tmp / "wt",
                           runner=runner, background=False, sink=sink)
    return perms, tool


def test_job_runs_on_branch_in_worktree_and_leaves_checkout_alone():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        repo = _repo(tmp)
        calls, results = [], []
        perms, tool = _tool(tmp, repo, _editing_runner(calls), results=results)
        orch = Orchestrator(load_config(), MockBackend(), MemoryStore(tmp / "m.db"),
                            registry=ToolRegistry([tool]), permissions=perms,
                            audit=AuditLog(tmp / "a.db"))
        try:
            ask = orch.handle("code in proj: make the greeting friendlier", "s")
            assert ask.startswith("Should I start a coding job in proj")
            assert calls == []                                  # nothing ran before "yes"
            done = orch.handle("yes", "s")
            assert "1 commit(s)" in done and "nothing was merged" in done
            assert results == [done]                            # announced via the notifier

            cmd, cwd = calls[0]
            assert "--auto-test" in cmd and "make the greeting friendlier" in cmd
            assert cwd != repo and cwd.parent == tmp / "wt"    # ran in its own worktree
            # The user's checkout is untouched; the change lives on the nandi/ branch only.
            assert (repo / "app.py").read_text(encoding="utf-8") == "print('hi')\n"
            assert _git(repo, "branch", "--show-current").strip() == "main"
            branch = tool.last.branch
            assert branch.startswith("nandi/make-the-greeting-friendlier")
            assert "hello" in _git(repo, "show", f"{branch}:app.py")
        finally:
            orch.memory.close()
            orch.audit.close()


def test_job_with_no_changes_cleans_up_branch():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        repo = _repo(tmp)
        _, tool = _tool(tmp, repo, lambda cmd, cwd, env, t: (0, "No changes made."))
        res = tool.run(tool.match("coding task for proj to do nothing"))
        assert "made no changes" in res.message
        assert "nandi/" not in _git(repo, "branch", "--list")


def test_rejects_unknown_repo_and_non_git_dir():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        plain = tmp / "plain"
        plain.mkdir()
        _, tool = _tool(tmp, plain, _editing_runner([]))
        assert "isn't a repo" in tool.validate(tool.match("code in other: x")).message
        assert "isn't a git repository" in tool.validate(tool.match("code in proj: x")).message


def test_status_and_matching():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        _, tool = _tool(tmp, tmp, _editing_runner([]))
        assert tool.match("how's the coding job?") == {"op": "status"}
        assert tool.run({"op": "status"}).message == "No coding job has run yet."
        assert tool.match("code is poetry") is None
