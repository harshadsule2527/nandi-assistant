"""Leo tools: capabilities the orchestrator can dispatch to.

Phase 1 ships three safe tools: reminders, file lookup (permitted dirs only),
and calendar read (local .ics). All are read-only or write only to Leo's own
data, so none requires confirmation.
"""

from __future__ import annotations

from .base import Tool, ToolResult
from .permissions import Permissions, load_permissions
from .registry import ToolRegistry

__all__ = ["Tool", "ToolResult", "ToolRegistry", "Permissions", "load_permissions", "build_registry"]


def build_registry(config, ltm=None) -> ToolRegistry:
    from .calendar_read import CalendarReadTool
    from .file_lookup import FileLookupTool
    from .reminders import ReminderStore, RemindersTool

    perms = load_permissions(config)
    store = ReminderStore(config.resolve_path(config.get("memory", "db_path", default="data/leo.db")))

    registry = ToolRegistry()
    registry.register(RemindersTool(store))
    registry.register(FileLookupTool(perms))
    registry.register(CalendarReadTool(ics_path=config.get("calendar", "ics_path", default="")))

    if ltm is not None:
        from .memory_tools import RecallTool, RememberTool
        top_k = int(config.get("memory", "ltm", "top_k", default=4))
        min_score = float(config.get("memory", "ltm", "min_score", default=0.1))
        registry.register(RememberTool(ltm))
        registry.register(RecallTool(ltm, top_k=top_k, min_score=min_score))
    return registry
