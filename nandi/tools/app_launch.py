"""App launch tool: open any installed application by name.

Apps are found through the ``AppIndex`` (Start menu, Store apps, Windows
built-ins and your own ``[apps.allow]`` nicknames), with fuzzy matching to
absorb speech-to-text slips ("note pad" -> Notepad, "chrome" -> Google
Chrome). Anything in ``[apps] deny`` is refused. Opening an app runs nothing
else, so it needs no confirmation (add "launch_app" to ``require_for`` if you
want it confirmed). Understands:
    "open notepad"
    "launch the calculator app"
    "start spotify"          ("start" only claims a confident app match)
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Callable

from .app_index import AppIndex
from .base import Tool, ToolResult, function_spec
from .permissions import Permissions

_MATCH_RE = re.compile(
    r"^\s*(?P<verb>open|launch|start)\s+(?:up\s+)?(?P<det>(?:the|my)\s+)?(?P<app>.+?)"
    r"(?:\s+app(?:lication)?)?\s*[.!?]?\s*$",
    re.IGNORECASE,
)


def default_launcher(target: str) -> None:
    if sys.platform == "win32":
        os.startfile(target)  # .exe on PATH, .lnk, URIs (ms-settings:) and shell:AppsFolder\...
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", target])
    else:
        subprocess.Popen([target], start_new_session=True)


class AppLaunchTool(Tool):
    name = "app_launch"
    description = "Open an installed application."
    confirm_action = "launch_app"

    def __init__(self, permissions: Permissions, launcher: Callable[[str], None] | None = None,
                 index: AppIndex | None = None):
        self.permissions = permissions
        self.launcher = launcher or default_launcher
        self.index = index or AppIndex(aliases=permissions.allowed_apps(),
                                       deny=permissions.denied_apps())

    def _args(self, spoken: str, cutoff: float = 80.0) -> dict:
        entry = self.index.find(spoken, cutoff=cutoff)
        return {"spoken": spoken,
                "app": entry.name if entry else None,
                "target": entry.target if entry else None}

    def match(self, text: str) -> dict | None:
        m = _MATCH_RE.match(text)
        if not m:
            return None
        spoken = m.group("app").strip().strip('"\'')
        if not spoken or len(spoken) > 60:
            return None
        if m.group("det"):
            # "my"/"the" usually just goes ("open the calculator"), but it can be part of a
            # name: "open my computer" is File Explorer, not Computer Management.
            whole = f"{m.group('det').strip()} {spoken}"
            entry = self.index.find_exact(whole)
            if entry is not None:
                return {"spoken": whole, "app": entry.name, "target": entry.target}
        # "start a timer" is chat, so "start" needs a confident match. Unknown
        # names aren't claimed: they may be files, or a job for the model.
        args = self._args(spoken, cutoff=90.0 if m.group("verb").lower() == "start" else 80.0)
        return args if args["app"] else None

    def functions(self) -> list[dict]:
        return [function_spec(
            "open_app",
            "Open (launch) an application installed on this PC, e.g. Spotify, Chrome, "
            "Word, VS Code, Notepad, Calculator, Settings.",
            {"name": {"type": "string", "description": "The app's name as the user said it."}},
            ["name"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        spoken = str(arguments.get("name", "")).strip()
        return self._args(spoken) if spoken else None

    def validate(self, args: dict) -> ToolResult | None:
        if args.get("app") is None:
            return ToolResult(False, f"I couldn't find an app called \"{args['spoken']}\" on this PC.")
        if self.index.is_denied(args["app"]) or self.index.is_denied(args["spoken"]):
            return ToolResult(False, f"{args['app']} is on my do-not-open list "
                                     "([apps] deny in config/permissions.toml).")
        return None

    def describe(self, args: dict) -> str:
        return f"open {args['app']}"

    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        try:
            self.launcher(args["target"])
        except OSError as exc:
            return ToolResult(False, f"I couldn't open {args['app']}: {exc}")
        return ToolResult(True, f"Opening {args['app']}.", {"app": args["app"], "target": args["target"]})
