"""Application assembly: build a fully-wired orchestrator from config.

Single place that constructs the model backend, memory, tool registry, and
permission gate, so every entry point (text chat, voice, HTTP service) builds
Leo the same way.
"""

from __future__ import annotations

from .audit import AuditLog
from .memory import LongTermMemory, MemoryStore, build_embedder
from .models import build_backend
from .models.heavy import HeavyModel
from .orchestrator import Orchestrator
from .tools import build_registry, load_permissions


def build_orchestrator(config) -> Orchestrator:
    db_path = config.resolve_path(config.get("memory", "db_path", default="data/leo.db"))
    backend = build_backend(config)
    memory = MemoryStore(db_path)

    ltm = None
    if config.get("memory", "ltm", "enabled", default=True):
        ltm = LongTermMemory(db_path, build_embedder(config))

    registry = build_registry(config, ltm=ltm)
    permissions = load_permissions(config)
    return Orchestrator(config, backend, memory, registry=registry,
                        permissions=permissions, ltm=ltm, audit=AuditLog(db_path),
                        heavy=HeavyModel.from_config(config, backend))
