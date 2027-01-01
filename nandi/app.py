"""Application assembly: build a fully-wired orchestrator from config.

Single place that constructs the model backend, memory, tool registry, and
permission gate, so every entry point (text chat, voice, HTTP service) builds
Nandi the same way.
"""

from __future__ import annotations

from .audit import AuditLog
from .mcp_client import McpToolset, start_mcp
from .memory import LongTermMemory, MemoryStore, build_embedder
from .models import build_live_backend
from .models.failover import FailoverBackend
from .models.heavy import HeavyModel
from .orchestrator import Orchestrator
from .tools import build_registry, load_permissions
from .tools.screen_read import GPU_BUSY, ScreenReadTool


def build_orchestrator(config) -> Orchestrator:
    db_path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
    # Starts a local Ollama that isn't running, and switches to it whenever it answers.
    backend = build_live_backend(config)
    memory = MemoryStore(db_path)

    ltm = None
    if config.get("memory", "ltm", "enabled", default=True):
        ltm = LongTermMemory(db_path, build_embedder(config))

    registry = build_registry(config, ltm=ltm, memory=memory)
    from .tools.checkpoint import CheckpointTool
    from .tools.projects import ProjectsTool
    from .tools.reply_preferences import ReplyPreferencesTool
    registry.register(CheckpointTool(memory))
    registry.register(ProjectsTool(memory))
    registry.register(ReplyPreferencesTool(config, memory))
    manager = start_mcp(config)  # MCP servers from config/permissions.toml
    if manager is not None:
        # A provider, not a fixed list: a server that reconnects later still gets its tools offered.
        registry.add_provider(McpToolset(manager, int(config.get("mcp", "max_result_chars", default=4000))))
    # The dashboard's capability list (and the resource sampler re-checks it for MCP tools).
    from .observability import telemetry_store
    from .observability.samplers import publish_capabilities, watch_registry
    watch_registry(registry)
    publish_capabilities(telemetry_store(), registry, force=True)
    permissions = load_permissions(config)
    orch = Orchestrator(config, backend, memory, registry=registry, adaptive=True,
                        permissions=permissions, ltm=ltm, audit=AuditLog(db_path),
                        heavy=HeavyModel.from_config(config, backend))
    for tool in registry.tools:
        if isinstance(tool, ScreenReadTool):
            # The vision model pushes the resident one out of the GPU: bring it back after.
            tool.rewarm_hook = orch.rewarm
            orch.vision = tool
            # While it looks, requests that need the everyday model are told to wait.
            orch.gpu_busy = lambda t=tool: GPU_BUSY if t.busy else None
    if isinstance(backend, FailoverBackend):
        # Ollama came back: load the model now, so your next request isn't the slow one.
        backend.on_change = lambda up: orch.rewarm() if up else None
    return orch
