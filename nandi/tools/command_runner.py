"""Scoped command runner: run allow-listed commands, always after confirmation.

A command runs only if it starts with a prefix listed under ``[commands]
allow`` in config/permissions.toml (whole tokens: allowing "git status" does
not allow "git push"). It runs WITHOUT a shell, so pipes, redirects and
chaining are not interpreted; they are rejected outright to avoid surprises.
Shell built-ins (dir, echo) need an explicit "cmd /c dir" entry. Understands:
    "run command git status"
    "execute ipconfig"
    "run git status"        (bare "run" only claims allow-listed commands)
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .base import Tool, ToolResult, function_spec
from .permissions import Permissions, split_command

_EXPLICIT_RE = re.compile(
    r"^\s*(?:run|execute)\s+(?:the\s+)?command\s+(?P<cmd>.+?)\s*$"
    r"|^\s*execute\s+(?P<cmd2>.+?)\s*$",
    re.IGNORECASE,
)
_BARE_RE = re.compile(r"^\s*run\s+(?P<cmd>.+?)\s*$", re.IGNORECASE)
_RUNNING_RE = re.compile(
    r"(?:(?:show me )?(?:which|what) (?:apps|programs|applications|processes) are "
    r"(?:currently )?running(?: right now)?|(?:list|show) (?:the )?running (?:apps|programs|applications|processes))",
    re.IGNORECASE,
)

# Rejected ANYWHERE in the command, not just as separate words: an allow-listed
# "cmd /c dir" or "powershell -c ..." would otherwise interpret "dir &del x".
_SHELL_CHARS = set("&|;<>^`\n\r")
_SHELL_SEQUENCES = ("$(",)
_MAX_OUTPUT = 1500


class CommandRunnerTool(Tool):
    name = "command_runner"
    description = "Run an allow-listed command (confirmation required)."
    confirm_action = "run_command"

    def __init__(self, permissions: Permissions, timeout: float = 30.0, cwd: str | Path | None = None):
        self.permissions = permissions
        self.timeout = timeout
        self.cwd = Path(cwd).expanduser() if cwd else Path.home()

    def match(self, text: str) -> dict | None:
        if _RUNNING_RE.fullmatch(text.strip().rstrip("?.!")) and self.permissions.is_command_allowed("tasklist"):
            return {"command": "tasklist"}
        m = _EXPLICIT_RE.match(text)
        if m:
            cmd = (m.group("cmd") or m.group("cmd2") or "").strip().strip("`")
            return {"command": cmd} if cmd else None
        m = _BARE_RE.match(text)
        if m:
            cmd = m.group("cmd").strip().strip("`")
            # Bare "run ..." is common in chat; only claim allow-listed commands.
            if cmd and self.permissions.is_command_allowed(cmd):
                return {"command": cmd}
        return None

    def functions(self) -> list[dict]:
        allowed = self.permissions.allowed_commands()
        listed = ", ".join(allowed) if allowed else "none yet"
        return [function_spec(
            "run_command",
            "Run ONE command-line program and get its output (the user confirms first). Only these "
            f"command prefixes are allowed: {listed}. No pipes, redirects or && chaining.",
            {"command": {"type": "string", "description": "The full command line, e.g. 'ipconfig'."}},
            ["command"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        cmd = str(arguments.get("command", "")).strip().strip("`")
        return {"command": cmd} if cmd else None

    def validate(self, args: dict) -> ToolResult | None:
        cmd = args["command"]
        try:
            tokens = split_command(cmd)
        except ValueError:
            return ToolResult(False, f"I couldn't parse the command \"{cmd}\".")
        if not tokens:
            return ToolResult(False, "That command is empty.")
        if _SHELL_CHARS & set(cmd) or any(s in cmd for s in _SHELL_SEQUENCES):
            return ToolResult(False, "I run one command at a time: pipes, redirects and "
                                     "chaining (&&, |, >) aren't allowed.")
        if not self.permissions.is_command_allowed(cmd):
            return ToolResult(
                False,
                f"I'm not allowed to run \"{cmd}\". Add it (or a prefix of it) under "
                "[commands] allow in config/permissions.toml.",
            )
        return None

    def describe(self, args: dict) -> str:
        return f"run the command \"{args['command']}\""

    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        cmd = args["command"]
        try:
            proc = subprocess.run(
                split_command(cmd), shell=False, capture_output=True, text=True,
                errors="replace", timeout=self.timeout, cwd=str(self.cwd),
            )
        except FileNotFoundError:
            return ToolResult(False, f"I couldn't find the program for \"{cmd}\".")
        except subprocess.TimeoutExpired:
            return ToolResult(False, f"\"{cmd}\" took longer than {self.timeout:.0f}s, so I stopped it.")
        except OSError as exc:
            return ToolResult(False, f"Couldn't run \"{cmd}\": {exc}")

        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if len(output) > _MAX_OUTPUT:
            output = output[:_MAX_OUTPUT] + "\n... (output truncated)"
        status = "finished" if proc.returncode == 0 else f"exited with code {proc.returncode}"
        msg = f"\"{cmd}\" {status}." + (f"\n{output}" if output else "")
        return ToolResult(proc.returncode == 0, msg, {"returncode": proc.returncode})
