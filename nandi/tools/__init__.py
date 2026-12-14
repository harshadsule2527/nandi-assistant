"""Nandi tools: capabilities the orchestrator can dispatch to.

Phase 1 safe tools: reminders, file lookup (permitted dirs only), calendar
read (local .ics), remember/recall. Phase 2 PC-control tools: open any
installed app, open files, write-and-open documents, command runner, file ops
and the coding agent (drives Aider), all bounded by config/permissions.toml
and confirmed per its ``[confirmation] require_for`` list. Each tool can be
reached by its phrase pattern or by the model through function calling.
"""

from __future__ import annotations

from .base import Tool, ToolResult
from .permissions import Permissions, load_permissions
from .registry import ToolRegistry

__all__ = ["Tool", "ToolResult", "ToolRegistry", "Permissions", "load_permissions", "build_registry",
           "build_coding_agent"]


def build_coding_agent(config, perms: Permissions, sink=None, background: bool = True,
                       runner=None):
    """The coding agent as configured (used by the registry, ``nandi diagnose fix`` and
    self-improvement, which passes a ``runner`` that stops when you start talking)."""
    from ..models.hosts import prefer_ipv4_loopback
    from .coding_agent import CodingAgentTool

    coding = config.get("coding", default={}) or {}
    return CodingAgentTool(
        perms,
        model=coding.get("model", "ollama_chat/qwen3-coder:30b"),
        api_base=prefer_ipv4_loopback(
            config.get("models", "ollama", "host", default="http://localhost:11434")),
        aider_cmd=coding.get("aider_cmd", "aider"),
        timeout=float(coding.get("timeout_secs", 1800)),
        worktree_dir=coding.get("worktree_dir", "~/.nandi/worktrees"),
        sink=sink,
        runner=runner,
        background=background,
    )


def build_registry(config, ltm=None) -> ToolRegistry:
    from .app_launch import AppLaunchTool
    from .calendar_read import CalendarReadTool
    from .command_runner import CommandRunnerTool
    from .file_lookup import FileLookupTool
    from .file_ops import FileOpsTool
    from .reminders import ReminderStore, RemindersTool

    from .app_index import AppIndex
    from .open_file import OpenFileTool
    from .write_document import WriteDocumentTool

    perms = load_permissions(config)
    store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/nandi.db")))
    try:  # Nandi's own folder for documents it writes (also the default allow_write root)
        perms.documents_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    apps = AppIndex(aliases=perms.allowed_apps(), deny=perms.denied_apps())

    registry = ToolRegistry()
    registry.register(RemindersTool(store))
    registry.register(FileLookupTool(perms))
    registry.register(CalendarReadTool(ics_path=config.get("calendar", "ics_path", default="")))
    from .web import OpenWebsiteTool, WebSettings, WebTool
    web = WebSettings.from_config(config)
    registry.register(WebTool(web))             # news fast path; search/read only when [web] enabled
    registry.register(OpenWebsiteTool(web))     # before files and apps: "open youtube.com", "... in chrome"
    registry.register(OpenFileTool(perms))      # before app launch: "open the file x" / "open x.pdf"
    registry.register(AppLaunchTool(perms, index=apps))
    registry.register(WriteDocumentTool(perms, index=apps))
    registry.register(CommandRunnerTool(
        perms,
        timeout=float(config.get("tools", "command_timeout_secs", default=30)),
        cwd=config.get("tools", "command_cwd", default="") or None,
    ))
    registry.register(FileOpsTool(perms))

    from ..scheduler.notify import deliver
    registry.register(build_coding_agent(config, perms, sink=deliver))

    if ltm is not None:
        from .memory_tools import ForgetTool, RecallTool, RememberTool
        top_k = int(config.get("memory", "ltm", "top_k", default=4))
        # 0 = use the embedder's own relevance threshold.
        min_score = float(config.get("memory", "ltm", "min_score", default=0) or 0) or None
        registry.register(ForgetTool(ltm))          # before remember: "forget that ..."
        registry.register(RememberTool(ltm))
        registry.register(RecallTool(ltm, top_k=top_k, min_score=min_score))
    return registry
