"""``nandi mcp``: start the configured MCP servers and list their tools, with what
Nandi may do with each, so the allow lists in config/permissions.toml are easy to write."""

from __future__ import annotations

from .config import servers_from_config


def list_servers(config) -> int:
    servers, problems = servers_from_config(config)
    for p in problems:
        print(f"config problem: {p}")
    if not servers:
        if config.get("mcp", "enabled", default=True):
            print("No MCP servers configured. Add one under [mcp.servers.<name>] in "
                  "config/permissions.toml (examples are in that file).")
        else:
            print("MCP is turned off ([mcp] enabled = false in config/nandi.toml).")
        return 1 if problems else 0
    from . import mcp_available

    if not mcp_available():
        print('The MCP SDK isn\'t installed: pip install -e ".[mcp]"')
        return 1
    from .manager import McpManager

    m = config.get("mcp", default={}) or {}
    print(f"Starting {len(servers)} server(s)... (the first start of an npx/uvx server downloads it)",
          flush=True)
    manager = McpManager(servers,
                         log_dir=config.resolve_path(config.get("logging", "dir", default="logs")),
                         startup_timeout=float(m.get("startup_timeout_secs", 60)),
                         call_timeout=float(m.get("call_timeout_secs", 60))).start()
    try:
        status = manager.status()
        tools = manager.tools()
        for cfg in servers:
            print(f"\n{cfg.name}  ({cfg.transport}: {cfg.url or ' '.join([cfg.command, *cfg.args])})")
            print(f"  {status[cfg.name]}")
            if status[cfg.name] != "connected":
                print(f"  see logs/mcp-{cfg.name}.log")
                continue
            for server, tool in tools:
                if server.name != cfg.name:
                    continue
                ann = tool.annotations
                destructive = bool(ann and ann.destructiveHint)
                if not cfg.allows(tool.name):
                    use = "not allowed"
                elif cfg.needs_confirmation(tool.name, destructive):
                    use = "allowed, asks first"
                else:
                    use = "allowed, runs directly"
                flags = " [destructive]" if destructive else (" [read-only]" if ann and ann.readOnlyHint else "")
                desc = (tool.description or "").strip().splitlines()[0][:90] if tool.description else ""
                print(f"  {tool.name:<28} {use:<24}{flags}  {desc}")
        print("\nAllow tools with `allow = [...]` and skip the question with `no_confirm = [...]` "
              "under [mcp.servers.<name>] in config/permissions.toml.")
        return 0 if all(s == "connected" for s in status.values()) else 1
    finally:
        manager.close()
