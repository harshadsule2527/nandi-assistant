"""MCP client: tools from Model Context Protocol servers, behind Nandi's permission gate.

Configure servers in config/permissions.toml (``[mcp.servers.<name>]``); see
``config`` for the rules. ``start_mcp`` connects them once per process, and
``build_mcp_tools`` turns their allowed tools into Nandi tools. ``python -m nandi mcp``
lists every server's tools so you can write the allow lists.
"""

from __future__ import annotations

import atexit

from ..logging_setup import get_logger
from .config import McpServerConfig, parse_servers, servers_from_config
from .tools import McpTool, McpToolset, build_mcp_tools, render_result

log = get_logger("nandi.mcp")

__all__ = ["McpServerConfig", "McpTool", "McpToolset", "build_mcp_tools", "get_manager",
           "parse_servers", "render_result", "servers_from_config", "start_mcp"]

_manager = None


def mcp_available() -> bool:
    try:
        import mcp  # noqa: F401
        return True
    except ImportError:
        return False


def start_mcp(config):
    """Connect the configured servers (once per process). None when there are none,
    MCP is off, or the ``mcp`` extra isn't installed."""
    global _manager
    if _manager is not None:
        return _manager
    servers, _problems = servers_from_config(config)
    if not servers:
        return None
    if not mcp_available():
        log.warning('MCP servers are configured but the MCP SDK isn\'t installed '
                    '(pip install -e ".[mcp]")')
        return None
    from .manager import McpManager

    m = config.get("mcp", default={}) or {}
    manager = McpManager(servers,
                         log_dir=config.resolve_path(config.get("logging", "dir", default="logs")),
                         startup_timeout=float(m.get("startup_timeout_secs", 60)),
                         call_timeout=float(m.get("call_timeout_secs", 60)))
    manager.start()
    atexit.register(manager.close)
    _manager = manager
    return manager


def get_manager():
    """This process's MCP manager, if ``start_mcp`` connected any servers."""
    return _manager
