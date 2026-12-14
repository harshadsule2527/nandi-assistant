"""Hand a change to Nandi's own code to the coding agent, after you approve it.

Shared by ``nandi diagnose fix`` (a bug the self-diagnosis found) and ``nandi research apply``
(an improvement the research agent proposed). The task is shown in full, nothing starts
without your "yes", the job runs on a new branch in its own worktree, nothing is merged or
pushed, and the run is audited.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class FixResult:
    started: bool
    made_changes: bool = False
    branch: str | None = None
    message: str = ""


def self_repo(perms) -> str | None:
    """The [coding.repos] name of Nandi's own checkout, if the coding agent may change it."""
    return next((name for name, cfg in perms.coding_repos().items()
                 if Path(cfg["path"]).resolve() == CODE_ROOT), None)


def run_self_fix(config, task: str, *, source: str, audit_args: dict, yes: bool = False,
                 on_start=None) -> FixResult:
    """Show ``task``, ask for a yes, run the coding job (in the foreground), audit it.

    ``on_start`` is called just before the job starts (to mark the record as started).
    """
    from ..audit import AuditLog
    from . import build_coding_agent, load_permissions

    perms = load_permissions(config)
    repo = self_repo(perms)
    if repo is None:
        return FixResult(False, message=(
            f"Nandi's own repo ({CODE_ROOT}) isn't under [coding.repos] in config/permissions.toml, "
            "so the coding agent may not change it. Add it there to allow this."))

    tool = build_coding_agent(config, perms, background=False)
    args = {"op": "run", "spoken": repo, "repo": repo, "task": task}
    invalid = tool.validate(args)
    if invalid is not None:
        return FixResult(False, message=invalid.message)

    print(f"The coding agent ({tool.model}) would get this task, in repo '{repo}':\n")
    print("    " + task.replace("\n", "\n    "))
    print("\nIt works on a new branch in its own worktree, starting from the last commit. Nothing "
          "is merged or pushed; you review the branch and merge it yourself.")
    if not yes:
        if not sys.stdin.isatty():
            return FixResult(False, message="Not starting: confirm with --yes when running "
                                            "non-interactively.")
        if input("Type yes to start the coding job: ").strip().lower() != "yes":
            return FixResult(False, message="Cancelled.")

    audit = AuditLog(config.resolve_path(config.get("memory", "db_path", default="data/nandi.db")))
    if on_start is not None:
        on_start()
    print("Coding job running (this can take a while)...", flush=True)
    try:
        try:
            result = tool.run(args)
        except Exception as exc:  # noqa: BLE001
            audit.record(source, tool.name, "code_change", {**audit_args, "repo": repo}, "error",
                         False, str(exc))
            return FixResult(True, message=f"The coding job failed: {exc}")
        branch = (result.data or {}).get("branch")
        made = (result.ok and "made no changes" not in result.message
                and "crashed" not in result.message)
        audit.record(source, tool.name, "code_change", {**audit_args, "repo": repo}, "ran", made,
                     result.message)
    finally:
        audit.close()
    return FixResult(True, made, branch, result.message)
