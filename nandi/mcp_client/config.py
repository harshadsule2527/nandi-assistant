"""MCP server settings, read from ``[mcp.servers.<name>]`` in config/permissions.toml.

They live in the permissions file because starting an MCP server runs a program,
and because which of its tools Nandi may use is a permission decision. Like the rest
of that file, it is deny-by-default:

* no server runs unless it is listed (and not ``enabled = false``);
* none of a server's tools is offered to the model unless ``allow`` names it;
* every call asks you first, unless ``no_confirm`` names the tool. A tool the server
  itself marks destructive is confirmed even then.

Patterns are shell-style globs on the server's own tool names (``"read_*"``, ``"*"``).
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

from ..logging_setup import get_logger

log = get_logger("nandi.mcp")

_SERVER_NAME = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


@dataclass
class McpServerConfig:
    name: str
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None
    cwd: str | None = None
    url: str = ""                       # streamable-HTTP server instead of a command
    allow: list[str] = field(default_factory=list)
    no_confirm: list[str] = field(default_factory=list)
    enabled: bool = True

    @property
    def transport(self) -> str:
        return "http" if self.url else "stdio"

    def allows(self, tool: str) -> bool:
        return any(fnmatch.fnmatchcase(tool, p) for p in self.allow)

    def needs_confirmation(self, tool: str, destructive: bool | None = None,
                           explicit_safe: bool = True) -> bool:
        if destructive:
            return True  # the server says it destroys something: always ask
        matched = [p for p in self.no_confirm if fnmatch.fnmatchcase(tool, p)]
        if not matched:
            return True
        # A blanket "*" in no_confirm never waives confirmation for tools that didn't
        # explicitly declare themselves non-destructive or read-only.
        if not explicit_safe and all(p == "*" for p in matched):
            return True
        return False


def _strings(value, what: str, name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    raise ValueError(f"[mcp.servers.{name}] {what} must be a list of strings")


def parse_servers(section: dict) -> tuple[list[McpServerConfig], list[str]]:
    """``[mcp.servers]`` -> (enabled server configs, problems found). Bad entries are skipped."""
    servers, problems = [], []
    for name, raw in (section or {}).items():
        try:
            if not _SERVER_NAME.match(name):
                raise ValueError(f"[mcp.servers.{name}]: names may use letters, digits, - and _ only")
            if not isinstance(raw, dict):
                raise ValueError(f"[mcp.servers.{name}] must be a table")
            env = raw.get("env")
            if env is not None and not (isinstance(env, dict)
                                        and all(isinstance(v, str) for v in env.values())):
                raise ValueError(f"[mcp.servers.{name}] env must be a table of strings")
            cfg = McpServerConfig(
                name=name, command=str(raw.get("command", "") or ""),
                args=_strings(raw.get("args"), "args", name), env=env,
                cwd=raw.get("cwd") or None, url=str(raw.get("url", "") or ""),
                allow=_strings(raw.get("allow"), "allow", name),
                no_confirm=_strings(raw.get("no_confirm"), "no_confirm", name),
                enabled=bool(raw.get("enabled", True)))
            if bool(cfg.command) == bool(cfg.url):
                raise ValueError(f"[mcp.servers.{name}] needs exactly one of command or url")
            if cfg.url:
                from urllib.parse import urlsplit
                parts = urlsplit(cfg.url)
                if parts.scheme not in ("http", "https") or not parts.hostname:
                    raise ValueError(f"[mcp.servers.{name}] url must be http:// or https://")
            if not cfg.allow:
                log.info("MCP server %s has no allow list: none of its tools will be offered", name)
            if cfg.enabled:
                servers.append(cfg)
        except ValueError as exc:
            problems.append(str(exc))
            log.error("%s", exc)
    return servers, problems


def servers_from_config(config) -> tuple[list[McpServerConfig], list[str]]:
    """Enabled servers from config/permissions.toml, honouring ``[mcp] enabled`` in nandi.toml."""
    if not config.get("mcp", "enabled", default=True):
        return [], []
    from ..tools.permissions import load_permissions

    return parse_servers(load_permissions(config).mcp_servers())
