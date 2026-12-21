"""Coding agent: hand a coding task to Aider, in an isolated git worktree.

Nandi doesn't implement its own code-editing agent; it drives Aider
(https://aider.chat), which already edits files, commits each change, and can
run the tests after every edit and fix failures (``--test-cmd`` +
``--auto-test``). Nandi adds the safety envelope around it:

  - only repos listed under ``[coding.repos]`` in config/permissions.toml;
  - every job works in a NEW branch inside its own ``git worktree``, so your
    checkout (and any uncommitted work in it) is never touched;
  - nothing is merged or pushed: you review the branch and merge it yourself;
  - starting a job needs confirmation (action class ``code_change``).

Jobs run in the background (they can take minutes); Nandi announces the result
through the notifier. Note the job starts from the repo's last COMMIT, so
uncommitted changes in your checkout aren't visible to it. Understands:
    "code in nandi: add a test for the reminder time parser"
    "coding task for nandi to rename the audit table"
    "how's the coding job"  /  "coding status"
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..logging_setup import get_logger
from .base import Tool, ToolResult, function_spec
from .permissions import Permissions, closest_name

log = get_logger("nandi.tools.coding")

_RUN_RE = re.compile(
    r"^\s*(?:code|coding\s+(?:task|job)|coder)\s+(?:in|on|for)\s+(?P<repo>[\w-]+(?:\s[\w-]+)?)"
    r"\s*(?:[:,]|\s+to\s+)\s*(?P<task>.+?)\s*$",
    re.IGNORECASE,
)
_STATUS_RE = re.compile(
    r"^\s*(?:how(?:'s|\s+is)\s+the\s+cod(?:ing|er)(?:\s+(?:job|task))?|coding\s+status"
    r"|is\s+the\s+coder\s+done)\b",
    re.IGNORECASE,
)

# (cmd, cwd, env, timeout) -> (returncode, combined output)
Runner = Callable[[list[str], Path, dict, float], tuple[int, str]]


def _subprocess_runner(cmd: list[str], cwd: Path, env: dict, timeout: float) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        return 124, out + f"\n[timed out after {timeout:.0f}s]"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _git(repo: Path, *args: str, timeout: float = 60.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 124, f"git {args[0] if args else ''} timed out after {timeout:.0f}s"
    except OSError as exc:
        return 127, str(exc)
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def _slug(text: str, words: int = 5) -> str:
    parts = re.findall(r"[a-z0-9]+", text.lower())[:words]
    return "-".join(parts) or "task"


@dataclass
class CodingJob:
    repo: str
    task: str
    branch: str
    worktree: Path
    base: str        # commit the job started from
    started: float
    result: str | None = None


class CodingAgentTool(Tool):
    name = "coding_agent"
    description = "Run a coding task with Aider on a new branch in an isolated worktree."

    def __init__(self, permissions: Permissions, model: str, api_base: str = "",
                 aider_cmd: str = "aider", timeout: float = 1800.0,
                 worktree_dir: str | Path = "~/.nandi/worktrees",
                 sink: Callable[..., None] | None = None,
                 runner: Runner | None = None, background: bool = True):
        self.permissions = permissions
        self.model = model
        self.api_base = api_base
        self.aider_cmd = aider_cmd
        self.timeout = timeout
        self.worktree_dir = Path(worktree_dir).expanduser()
        self.sink = sink
        self.runner = runner or _subprocess_runner
        # A stand-in runner (tests) needs no Aider; a real one (``runner.real``) does.
        self._custom_runner = runner is not None and not getattr(runner, "real", False)
        self.background = background
        self._lock = threading.Lock()
        self.current: CodingJob | None = None
        self.last: CodingJob | None = None

    # -- Tool interface ---------------------------------------------------------

    def match(self, text: str) -> dict | None:
        if _STATUS_RE.match(text):
            return {"op": "status"}
        m = _RUN_RE.match(text)
        if not m:
            return None
        spoken = m.group("repo").strip()
        return {"op": "run", "spoken": spoken, "task": m.group("task").strip(),
                "repo": closest_name(spoken, self.permissions.coding_repos())}

    def confirm_action_for(self, args: dict) -> str | None:
        return "code_change" if args["op"] == "run" else None

    def functions(self) -> list[dict]:
        repos = ", ".join(self.permissions.coding_repos()) or "none configured"
        return [function_spec(
            "coding_task",
            "Start a background coding job that edits a code repository with an AI coder (on a new "
            f"git branch; the user confirms first), or check its status. Repos: {repos}.",
            {
                "action": {"type": "string", "enum": ["start", "status"]},
                "repo": {"type": "string", "description": "Repo name (start only)."},
                "task": {"type": "string", "description": "What to change, in detail (start only)."},
            },
            ["action"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        if str(arguments.get("action", "start")).lower() == "status":
            return {"op": "status"}
        spoken = str(arguments.get("repo", "")).strip()
        task = str(arguments.get("task", "")).strip()
        if not spoken or not task:
            return None
        return {"op": "run", "spoken": spoken, "task": task,
                "repo": closest_name(spoken, self.permissions.coding_repos())}

    def validate(self, args: dict) -> ToolResult | None:
        if args["op"] != "run":
            return None
        if args.get("repo") is None:
            return ToolResult(False, f"\"{args['spoken']}\" isn't a repo I'm allowed to code in. "
                                     "Add it under [coding.repos] in config/permissions.toml.")
        path = self.permissions.coding_repos()[args["repo"]]["path"]
        if not path.exists() or _git(path, "rev-parse", "--is-inside-work-tree")[1] != "true":
            return ToolResult(False, f"{path} isn't a git repository, so I can't work on a branch there.")
        if not self._custom_runner and shutil.which(self.aider_cmd) is None:
            return ToolResult(False, "Aider isn't installed. Install it with: "
                                     "uv tool install --python 3.12 aider-chat")
        if self.current is not None:
            return ToolResult(False, f"I'm still working on \"{self.current.task}\" in "
                                     f"{self.current.repo}. Ask me for the coding status.")
        return None

    def describe(self, args: dict) -> str:
        return (f"start a coding job in {args['repo']} on a new branch, to "
                f"\"{args['task']}\" (uses {self.model})")

    def run(self, args: dict) -> ToolResult:
        if args["op"] == "status":
            return self._status()
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        repo_cfg = self.permissions.coding_repos()[args["repo"]]
        repo_path: Path = repo_cfg["path"]

        with self._lock:
            if self.current is not None:
                return ToolResult(False, f"I'm still working on \"{self.current.task}\" in "
                                         f"{self.current.repo}. Ask me for the coding status.")
            branch = f"nandi/{_slug(args['task'])}-{datetime.now():%Y%m%d-%H%M%S}"
            worktree = self.worktree_dir / f"{args['repo']}-{branch.split('/', 1)[1]}"
            worktree.parent.mkdir(parents=True, exist_ok=True)
            rc_head, base = _git(repo_path, "rev-parse", "HEAD")
            if rc_head != 0 or not base:
                return ToolResult(False, f"{repo_path} has no commits yet, so I can't branch from it.")
            rc, out = _git(repo_path, "worktree", "add", "-b", branch, str(worktree), base)
            if rc != 0:
                return ToolResult(False, f"I couldn't create a worktree for the job: {out}")

            job = CodingJob(args["repo"], args["task"], branch, worktree, base, time.time())
            self.current = job
        if self.background:
            threading.Thread(target=self._run_job, args=(job, repo_path, repo_cfg["test_cmd"]),
                             name="nandi-coding-job", daemon=True).start()
            return ToolResult(True, f"Started coding in {job.repo} on branch {branch}. "
                                    "I'll let you know when it's done.", {"branch": branch})
        self._run_job(job, repo_path, repo_cfg["test_cmd"])
        return ToolResult(True, job.result or "", {"branch": branch})

    # -- the job ----------------------------------------------------------------

    def _aider_command(self, task: str, test_cmd: str | None) -> list[str]:
        cmd = [self.aider_cmd, "--model", self.model, "--message", task,
               "--yes-always", "--no-pretty", "--no-stream", "--no-fancy-input",
               "--no-check-update", "--analytics-disable", "--no-show-model-warnings",
               "--no-gitignore"]
        if test_cmd:
            cmd += ["--test-cmd", test_cmd, "--auto-test"]
        return cmd

    def _run_job(self, job: CodingJob, repo_path: Path, test_cmd: str | None) -> None:
        env = dict(os.environ)
        if self.api_base:
            env["OLLAMA_API_BASE"] = self.api_base
        log.info("coding job started", extra={"repo": job.repo, "branch": job.branch})
        try:
            rc, output = self.runner(self._aider_command(job.task, test_cmd), job.worktree,
                                     env, self.timeout)
            from ..redact import redact
            (job.worktree.parent / f"{job.worktree.name}.aider.log").write_text(
                redact(output), encoding="utf-8", errors="replace")
            job.result = self._summarize(job, repo_path, rc, output)
        except Exception as exc:  # noqa: BLE001 - a crashed job must still report back
            log.exception("coding job failed")
            _, commits = _git(job.worktree, "log", "--oneline", f"{job.base}..HEAD")
            if not [c for c in commits.splitlines() if c.strip()]:
                _git(repo_path, "worktree", "remove", "--force", str(job.worktree))
                _git(repo_path, "branch", "-D", job.branch)
            job.result = f"The coding job in {job.repo} crashed: {exc}"
        finally:
            with self._lock:
                self.current, self.last = None, job
        log.info("coding job finished", extra={"repo": job.repo, "branch": job.branch})
        if self.sink is not None:
            self.sink("Coding job", job.result, spoken=self._spoken(job))

    @staticmethod
    def _spoken(job: CodingJob) -> str:
        """The result as a sentence worth hearing: no branch names, paths or git commands."""
        result = job.result or ""
        if "crashed" in result:
            return f"The coding job in {job.repo} crashed. Ask me for the coding status for details."
        if "made no changes" in result:
            return f"The coding job in {job.repo} finished without making any changes."
        return (f"The coding job in {job.repo} is finished. The changes are on their own branch and "
                "nothing was merged. Ask me for the coding status for details.")

    def _summarize(self, job: CodingJob, repo_path: Path, rc: int, output: str) -> str:
        mins = (time.time() - job.started) / 60
        _, commits = _git(job.worktree, "log", "--oneline", f"{job.base}..HEAD")
        commits = [c for c in commits.splitlines() if c.strip()]
        if not commits:
            # Nothing to review: clean up the empty worktree and branch.
            _git(repo_path, "worktree", "remove", "--force", str(job.worktree))
            _git(repo_path, "branch", "-D", job.branch)
            tail = output.strip().splitlines()[-3:]
            why = (" Aider said: " + " ".join(tail)) if tail else ""
            return f"The coding job in {job.repo} made no changes after {mins:.0f} min.{why}"
        _, stat = _git(job.worktree, "diff", "--shortstat", job.base, "HEAD")
        status = "" if rc == 0 else f" Aider exited with code {rc}, so check it carefully."
        return (f"Coding job in {job.repo} finished in {mins:.0f} min: {len(commits)} commit(s), "
                f"{stat.strip() or 'no diff'}. It's on branch {job.branch} (worktree {job.worktree}); "
                f"nothing was merged.{status} To keep it: git merge {job.branch}")

    def _status(self) -> ToolResult:
        job = self.current
        if job is not None:
            mins = (time.time() - job.started) / 60
            return ToolResult(True, f"Still working on \"{job.task}\" in {job.repo} "
                                    f"({mins:.0f} min so far, branch {job.branch}).")
        if self.last is not None:
            return ToolResult(True, f"No job running. Last one: {self.last.result}")
        return ToolResult(True, "No coding job has run yet.")
