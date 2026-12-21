"""Connections to MCP servers, kept open on a background event loop.

The MCP SDK is async; Nandi's orchestrator is synchronous and threaded. The manager
runs one asyncio loop in a daemon thread. Each server gets a long-lived task that
opens the transport and ``ClientSession`` (the SDK's context managers must be
entered and left in the same task), lists the tools, then waits until asked to
close. Nandi's threads call tools through ``call()``, which hands the request to
that loop and waits for the answer with a timeout.

A server's stderr goes to ``logs/mcp-<name>.log`` rather than Nandi's console.
``ping`` checks a server is still answering (the watchdog uses it), and
``reconnect`` restarts one.
"""

from __future__ import annotations

import asyncio
import threading
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from ..logging_setup import get_logger
from .config import McpServerConfig

log = get_logger("nandi.mcp")
_MAX_TOOL_PAGES = 50
_MAX_STDERR_LOG_BYTES = 5 * 1024 * 1024


def _trim_log(path: Path, max_bytes: int = _MAX_STDERR_LOG_BYTES) -> None:
    """Rotate a single-backup log file when it grows past ``max_bytes``."""
    try:
        if path.exists() and path.stat().st_size > max_bytes:
            backup = path.with_suffix(path.suffix + ".1")
            path.replace(backup)
    except OSError:
        pass


@dataclass
class _Conn:
    cfg: McpServerConfig
    session: object | None = None
    tools: list = field(default_factory=list)       # mcp.types.Tool, every tool the server has
    error: str | None = None
    stop: asyncio.Event | None = None
    task: asyncio.Task | None = None

    @property
    def state(self) -> str:
        if self.session is not None:
            return "connected"
        return f"failed: {self.error}" if self.error else "not connected"


class McpManager:
    def __init__(self, servers: list[McpServerConfig], log_dir: str | Path = "logs",
                 startup_timeout: float = 60.0, call_timeout: float = 60.0):
        self.servers = {s.name: s for s in servers}
        self.log_dir = Path(log_dir)
        self.startup_timeout = float(startup_timeout)
        self.call_timeout = float(call_timeout)
        self._conns: dict[str, _Conn] = {}
        self.version = 0  # bumped whenever a server connects or drops (tool lists may change)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------------

    def start(self) -> "McpManager":
        """Start the loop and connect every server (in parallel). Never raises:
        a server that won't start is logged and left out."""
        with self._lock:
            if self._loop is None:
                ready = threading.Event()

                def run() -> None:
                    self._loop = asyncio.new_event_loop()  # Proactor on Windows: subprocesses work
                    asyncio.set_event_loop(self._loop)
                    ready.set()
                    self._loop.run_forever()

                self._thread = threading.Thread(target=run, name="nandi-mcp", daemon=True)
                self._thread.start()
                ready.wait(5)
        futures = {name: self._submit(self._open(cfg)) for name, cfg in self.servers.items()}
        for name, fut in futures.items():
            try:
                fut.result(self.startup_timeout + 5)
            except Exception as exc:  # noqa: BLE001
                fut.cancel()
                log.error("MCP server %s did not start: %s", name, exc)
        return self

    def close(self) -> None:
        """Close every session (servers started by Nandi are stopped)."""
        with self._lock:
            loop = self._loop
            thread = self._thread
            if loop is None:
                return
        try:
            self._submit(self._close_all()).result(10)
        except Exception:  # noqa: BLE001 - shutting down anyway
            log.exception("closing MCP servers")
        with self._lock:
            loop = self._loop
            self._loop = None
            self._thread = None
        if loop is not None:
            try:
                loop.call_soon_threadsafe(loop.stop)
            except RuntimeError:
                pass
            if thread is not None:
                thread.join(timeout=5)
            if not loop.is_running():
                try:
                    loop.close()
                except Exception:  # noqa: BLE001
                    pass

    def _submit(self, coro):
        with self._lock:
            loop = self._loop
        if loop is None:
            coro.close()
            raise RuntimeError("the MCP manager isn't running")
        return asyncio.run_coroutine_threadsafe(coro, loop)

    # -- one server --------------------------------------------------------------

    async def _open(self, cfg: McpServerConfig) -> None:
        old = self._conns.get(cfg.name)
        if old is not None and old.task is not None and not old.task.done():
            await self._close(cfg.name)
        conn = _Conn(cfg=cfg, stop=asyncio.Event())
        self._conns[cfg.name] = conn
        ready: asyncio.Future = asyncio.get_running_loop().create_future()
        conn.task = asyncio.create_task(self._serve(conn, ready), name=f"mcp-{cfg.name}")
        try:
            await asyncio.wait_for(asyncio.shield(ready), self.startup_timeout)
        except asyncio.TimeoutError:
            conn.error = f"no answer within {self.startup_timeout:.0f}s"
            conn.stop.set()
            conn.task.cancel()
            try:
                await asyncio.wait_for(asyncio.gather(conn.task, return_exceptions=True), 5)
            except asyncio.TimeoutError:
                pass
            raise RuntimeError(conn.error) from None

    async def _serve(self, conn: _Conn, ready: asyncio.Future) -> None:
        from mcp import ClientSession

        cfg = conn.cfg
        errlog = None
        try:
            async with AsyncExitStack() as stack:
                if cfg.transport == "http":
                    from mcp.client.streamable_http import streamablehttp_client

                    read, write, _ = await stack.enter_async_context(streamablehttp_client(cfg.url))
                else:
                    from mcp import StdioServerParameters
                    from mcp.client.stdio import stdio_client

                    self.log_dir.mkdir(parents=True, exist_ok=True)
                    log_path = self.log_dir / f"mcp-{cfg.name}.log"
                    _trim_log(log_path)
                    errlog = open(log_path, "a",  # noqa: SIM115
                                  encoding="utf-8", errors="replace")
                    params = StdioServerParameters(command=cfg.command, args=cfg.args, env=cfg.env,
                                                   cwd=cfg.cwd)
                    read, write = await stack.enter_async_context(stdio_client(params, errlog=errlog))
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                conn.tools = await self._list_tools(session)
                conn.session, conn.error = session, None
                self.version += 1
                log.info("MCP server %s connected", cfg.name,
                         extra={"server": cfg.name, "tools": [t.name for t in conn.tools]})
                if not ready.done():
                    ready.set_result(True)
                await conn.stop.wait()
        except asyncio.CancelledError:
            raise
        except BaseException as exc:  # noqa: BLE001 - includes anyio's ExceptionGroups
            conn.error = _describe(exc)
            log.warning("MCP server %s stopped: %s", cfg.name, conn.error)
            if not ready.done():
                ready.set_exception(RuntimeError(conn.error))
        finally:
            if conn.session is not None:
                self.version += 1
            conn.session = None
            if errlog is not None:
                errlog.close()

    @staticmethod
    async def _list_tools(session) -> list:
        tools, cursor, seen_cursors = [], None, set()
        for _ in range(_MAX_TOOL_PAGES):
            result = await session.list_tools(cursor)
            tools.extend(result.tools)
            cursor = result.nextCursor
            if not cursor or cursor in seen_cursors:
                return tools
            seen_cursors.add(cursor)
        log.warning("MCP server exceeded %d tool pages; truncating tool list", _MAX_TOOL_PAGES)
        return tools

    async def _close(self, name: str) -> None:
        conn = self._conns.get(name)
        if conn is None or conn.task is None:
            return
        conn.stop.set()
        try:
            await asyncio.wait_for(conn.task, 10)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            conn.task.cancel()
            try:
                await asyncio.wait_for(asyncio.gather(conn.task, return_exceptions=True), 5)
            except asyncio.TimeoutError:
                pass

    async def _close_all(self) -> None:
        await asyncio.gather(*(self._close(n) for n in list(self._conns)), return_exceptions=True)

    # -- used by Nandi's threads ------------------------------------------------------

    def tools(self) -> list[tuple[McpServerConfig, object]]:
        """(server config, mcp Tool) for every tool of every connected server."""
        out = []
        for conn in list(self._conns.values()):
            if conn.session is not None:
                out.extend((conn.cfg, t) for t in conn.tools)
        return out

    def call(self, server: str, tool: str, arguments: dict):
        """Call a tool and wait for the result (``mcp.types.CallToolResult``)."""
        conn = self._conns.get(server)
        if conn is None or conn.session is None:
            raise RuntimeError(f"MCP server {server} isn't connected"
                               + (f" ({conn.error})" if conn and conn.error else ""))
        coro = conn.session.call_tool(tool, arguments,
                                      read_timeout_seconds=timedelta(seconds=self.call_timeout))
        fut = self._submit(coro)
        try:
            return fut.result(self.call_timeout + 5)
        except TimeoutError:
            fut.cancel()
            raise RuntimeError(f"{server} didn't answer {tool} within {self.call_timeout:.0f}s") from None

    def ping(self, server: str, timeout: float = 5.0) -> bool:
        conn = self._conns.get(server)
        if conn is None or conn.session is None:
            return False
        fut = None
        try:
            fut = self._submit(conn.session.send_ping())
            fut.result(timeout)
            return True
        except Exception:  # noqa: BLE001
            if fut is not None:
                fut.cancel()
            return False

    def reconnect(self, server: str) -> None:
        cfg = self.servers[server]
        self._submit(self._open(cfg)).result(self.startup_timeout + 5)

    def status(self) -> dict[str, str]:
        return {name: (self._conns[name].state if name in self._conns else "not connected")
                for name in self.servers}


def _describe(exc: BaseException) -> str:
    """One line for an exception, unwrapping anyio's exception groups."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    text = str(exc) or type(exc).__name__
    return f"{type(exc).__name__}: {text}" if text != type(exc).__name__ else text
