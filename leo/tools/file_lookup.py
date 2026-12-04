"""File lookup tool: find files by name within permitted directories only.

Read-only and safe, but strictly bounded by the permission gate: it searches
ONLY directories listed in config/permissions.toml ([filesystem] allow_read).
With none configured it searches nothing and tells the user how to allow a
directory. Understands phrases like:
    "find file budget.xlsx"
    "search for notes"
    "locate report"
"""

from __future__ import annotations

import os
import re

from .base import Tool, ToolResult, function_spec
from .permissions import Permissions

_MATCH_RE = re.compile(
    r"^\s*(?:find|search(?:\s+for)?|locate|look\s+for)\s+(?:the\s+)?(?:files?\s+)?"
    r"(?:(?:named|called|matching)\s+)?(?P<query>.+?)\s*\??\s*$",
    re.IGNORECASE,
)

# "search the web for X" / "look for X online" is an internet search, not a file search.
_ONLINE_RE = re.compile(
    r"^(?:the\s+)?(?:web|internet|net|google|online)\b"
    r"|\b(?:online|on\s+(?:the\s+)?(?:web|internet|google))\s*$",
    re.IGNORECASE,
)

_MAX_RESULTS = 25
_MAX_SCANNED = 200_000  # safety cap on entries walked


class FileLookupTool(Tool):
    name = "file_lookup"
    description = "Find files by name within permitted directories."
    confirm_action = None  # read-only

    def __init__(self, permissions: Permissions):
        self.permissions = permissions

    def match(self, text: str) -> dict | None:
        m = _MATCH_RE.match(text)
        if not m:
            return None
        query = m.group("query").strip().strip('"\'')
        # Avoid hijacking unrelated "find"/"look for" sentences.
        if not query or len(query) > 100 or _ONLINE_RE.search(query):
            return None
        return {"query": query}

    def functions(self) -> list[dict]:
        return [function_spec(
            "find_files",
            "List files whose names contain some text (without opening them). Use when the user "
            "asks where a file is or which files exist.",
            {"query": {"type": "string", "description": "Text the file name contains."}},
            ["query"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        query = str(arguments.get("query", "")).strip()
        return {"query": query} if query else None

    def run(self, args: dict) -> ToolResult:
        query = args["query"].lower()
        dirs = self.permissions.allow_read_dirs()
        if not dirs:
            return ToolResult(
                False,
                "I'm not allowed to search any folders yet. Add one under "
                "[filesystem] allow_read in config/permissions.toml (e.g. "
                "allow_read = [\"C:/Users/you/Documents\"]).",
            )

        hits: list[str] = []
        scanned = 0
        for base in dirs:
            for root, _dirs, files in os.walk(base):
                for fname in files:
                    scanned += 1
                    if query in fname.lower():
                        hits.append(os.path.join(root, fname))
                        if len(hits) >= _MAX_RESULTS:
                            break
                if len(hits) >= _MAX_RESULTS or scanned >= _MAX_SCANNED:
                    break
            if len(hits) >= _MAX_RESULTS or scanned >= _MAX_SCANNED:
                break

        if not hits:
            where = ", ".join(str(d) for d in dirs)
            return ToolResult(True, f"No files matching \"{args['query']}\" in: {where}.")

        shown = "\n".join(f"  {h}" for h in hits)
        more = " (showing first 25)" if len(hits) >= _MAX_RESULTS else ""
        return ToolResult(True, f"Found {len(hits)} match(es){more}:\n{shown}",
                          {"count": len(hits), "paths": hits})
