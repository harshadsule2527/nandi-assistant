"""Nandi tools: capabilities the orchestrator can dispatch to.

Phase 1 safe tools: reminders, file lookup (permitted dirs only), calendar
read (local .ics), remember/recall. Phase 2 PC-control tools: open any
installed app, volume / media / brightness / lock (system_control), screen reading
with a local vision model (screen_read), app usage (app_usage), the morning brief (morning_brief), desktop clicks (desktop_click), open files, write-and-open documents, command runner, file ops
and the coding agent (drives Aider), all bounded by config/permissions.toml
and confirmed per its ``[confirmation] require_for`` list. Each tool can be
reached by its phrase pattern or by the model through function calling.
"""

from __future__ import annotations

import sys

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


def build_registry(config, ltm=None, memory=None) -> ToolRegistry:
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
    local_only = config.get("privacy", "local_only", default=True)
    if not local_only:
        try:
            perms.documents_dir().mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        apps = AppIndex(aliases=perms.allowed_apps(), deny=perms.denied_apps())

    from .web import OpenWebsiteTool, WebSettings, WebTool
    web = WebSettings.from_config(config)
    web_tool = WebTool(web)
    usage_store = None
    if sys.platform == "win32":
        from ..usage.tracker import UsageSettings, UsageStore
        usage = UsageSettings.from_config(config)
        usage_store = UsageStore(UsageSettings.db_path(config)) if usage.enabled else None
    raw_ics = str(config.get("calendar", "ics_path", default="") or "").strip()
    ics_path = str(config.resolve_path(raw_ics)) if raw_ics else ""

    registry = ToolRegistry()
    if local_only:
        from .file_organizer import FileOrganizerTool
        registry.register(FileOrganizerTool(config, perms))
    from .desktop_workspace import DesktopWorkspaceTool
    registry.register(DesktopWorkspaceTool(perms, config=config if local_only else None, memory=memory))
    from .schedule import ScheduleTool
    registry.register(ScheduleTool())
    registry.register(RemindersTool(store))
    if not local_only:
        registry.register(FileLookupTool(perms))
    registry.register(CalendarReadTool(ics_path=ics_path))
    from .clock import ClockTool
    # "What time is it?": the PC's clock, fast path only (the 7B guessed the time; no
    # functions are offered, so the model's tool list is unchanged).
    registry.register(ClockTool())
    from .morning_brief import BriefSettings, MorningBriefTool
    if memory is not None:
        from .routines import RoutinesTool
        registry.register(RoutinesTool(config, memory))
    # "Good morning" / "what does my day look like": calendar, reminders, yesterday's PC
    # time and the news, from the tools around it.
    brief = MorningBriefTool(BriefSettings.from_config(config), reminders=store,
                             ics_path=ics_path, web=web_tool, usage=usage_store,
                             memory=memory, config=config)
    registry.register(brief)
    from .screen_read import ScreenReadTool, VisionSettings
    vision = ScreenReadTool.from_config(config) if VisionSettings.from_config(config).enabled else None
    if memory is not None:
        from .work_context import WorkContextTool
        from .smart_check_in import SmartCheckInTool
        from .personal_memory import PersonalMemoryTool
        from .task_plan import TaskPlanTool
        from .documents import DocumentsTool
        work = WorkContextTool(config, memory, brief)
        registry.register(DocumentsTool(config, memory, getattr(ltm, "embedder", None), vision))
        registry.register(TaskPlanTool(memory, work))
        from .workflow import WorkflowTool
        registry.register(WorkflowTool(config, memory, registry.tools))
        registry.register(PersonalMemoryTool(memory))
        registry.register(work)
        registry.register(SmartCheckInTool(config, memory, brief))
    if not local_only:
        registry.register(web_tool)
        websites = OpenWebsiteTool(web)
        if sys.platform == "win32":
            from .browser_session import BrowserSessionTool
            registry.register(BrowserSessionTool(websites, perms))
        registry.register(websites)
    if vision is not None:
        # "What's on my screen?" (local vision model). Its place in the model's tool list
        # matters to qwen2.5:7b (eval, 3 runs per case, 2026-12-15): here, "can you read the
        # text in this window" called it 3/3; next to the system controls, 0/3.
        registry.register(vision)
    if sys.platform == "win32":  # which app is in front: Windows APIs
        from .app_usage import AppUsageTool
        # Registered even when tracking is off, so "what apps did I use?" gets "it's off",
        # not a made-up answer from the model. Placed by the eval again (3 runs per case,
        # 2026-12-15): here, nothing got worse, and "show me which programs are running"
        # (3/3) and a reminder case (0/3 -> 3/3) got better; next to the system controls,
        # that command request was never run (0/3).
        registry.register(AppUsageTool(usage_store, enabled=usage.enabled))
        from .desktop_control import DesktopControlTool
        # "Click Save", "what can I click in Chrome": Windows UI Automation. Eval (3 runs per
        # case, 2026-12-15): in every position it made qwen2.5:7b answer "I already paid the
        # electricity bill, you can drop that reminder" with "Reminder removed" without
        # removing it; that phrasing is now on the reminders fast path, and with it no position
        # was worse than another (here and after file ops: 51/57 each; the rest is run-to-run noise).
        if not local_only:
            registry.register(DesktopControlTool(perms))
    if not local_only:
        registry.register(OpenFileTool(perms))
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

    if sys.platform == "win32":  # volume, media, brightness, lock: Windows APIs
        from .system_control import SystemControlTool
        # Placed here on purpose. The model is offered functions in registry order, and
        # qwen2.5:7b is sensitive to it (tool-calling eval, 3 runs per case, 2026-12-15):
        # with these four near the top, "I want to watch the holiday video..." stopped
        # opening the file (3/3 -> 0/3); after the memory tools, "for future reference,
        # I'm vegetarian" stopped being remembered (3/3 -> 0/3). Here, just before the
        # memory tools, nothing got worse. Their fast-path patterns match whole sentences
        # no other tool claims, so the position doesn't change dispatch.
        registry.register(SystemControlTool(
            step=int(config.get("tools", "system_step_percent", default=10))))

    if ltm is not None:
        from .memory_tools import ForgetTool, RecallTool, RememberTool
        top_k = int(config.get("memory", "ltm", "top_k", default=4))
        # 0 = use the embedder's own relevance threshold.
        min_score = float(config.get("memory", "ltm", "min_score", default=0) or 0) or None
        registry.register(ForgetTool(ltm))          # before remember: "forget that ..."
        registry.register(RememberTool(ltm))
        registry.register(RecallTool(ltm, top_k=top_k, min_score=min_score))
    # Direct corrections remain separate from the ordered, model-callable memory tools.
    from .memory_tools import CorrectMemoryTool
    registry.register(CorrectMemoryTool(ltm))
    if local_only:
        from .local_only import LocalOnlyTool
        registry.register(LocalOnlyTool(web_tool))
    return registry
