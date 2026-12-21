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
import time
from pathlib import Path

from .base import Tool, ToolResult, function_spec
from .permissions import Permissions

_MATCH_RE = re.compile(
    r"^\s*(?:find|search(?:\s+for)?|locate|look\s+for)\s+(?:the\s+)?(?P<file_kw>files?\s+)?"
    r"(?:(?:named|called|matching)\s+)?(?P<query>.+?)\s*\??\s*$",
    re.IGNORECASE,
)

# "search the web for X" / "look for X online" is an internet search, not a file search.
_ONLINE_RE = re.compile(
    r"^(?:the\s+)?(?:web|internet|net|google|online)\b"
    r"|\b(?:online|on\s+(?:the\s+)?(?:web|internet|google))\s*$",
    re.IGNORECASE,
)
# General questions that start with "find out ...", "look for a good ...", etc.
_NOT_FILE_RE = re.compile(
    r"^(?:out\b|how\b|why\b|what\b|where\b|when\b|who\b|a\s+way\b|someone\b|something\b)",
    re.IGNORECASE,
)
# "budget in my documents" / "report inside downloads folder"
_IN_FOLDER_RE = re.compile(
    r"^(?P<q>.+?)\s+(?:in|inside|under|from)\s+(?:my\s+|the\s+)?(?P<folder>[\w ._-]{2,40}?)"
    r"(?:\s+(?:folder|directory|dir))?\s*$",
    re.IGNORECASE,
)
_KNOWN_FOLDERS = frozenset({
    "documents", "downloads", "desktop", "pictures", "music", "videos", "home",
})
_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".tox",
    ".mypy_cache", ".pytest_cache", "AppData", "$RECYCLE.BIN", "System Volume Information",
})

_MAX_RESULTS = 25
_MAX_SCANNED = 200_000  # safety cap on entries walked
_MAX_SECS = 5.0         # wall-clock cap so huge trees don't stall a turn


class FileLookupTool(Tool):
    name = "file_lookup"
    description = "Find files by name within permitted directories."
    confirm_action = None  # read-only

    def __init__(self, permissions: Permissions):
        self.permissions = permissions

    def _split_folder(self, query: str) -> tuple[str, str | None]:
        m = _IN_FOLDER_RE.match(query)
        if not m:
            return query, None
        folder = m.group("folder").strip().strip('"\'')
        low = folder.lower()
        allowed_names = {d.name.lower() for d in self.permissions.allow_read_dirs()}
        if low in _KNOWN_FOLDERS or low in allowed_names:
            q = m.group("q").strip().strip('"\'')
            if q:
                return q, folder
        return query, None

    def match(self, text: str) -> dict | None:
        m = _MATCH_RE.match(text)
        if not m:
            return None
        has_file_kw = bool(m.group("file_kw"))
        query = m.group("query").strip().strip('"\'')
        # Avoid hijacking unrelated "find"/"look for" sentences.
        if not query or len(query) > 100 or _ONLINE_RE.search(query):
            return None
        if not has_file_kw and _NOT_FILE_RE.search(query):
            return None
        query, folder = self._split_folder(query)
        if not has_file_kw and folder is None and len(query.split()) > 6:
            return None
        out = {"query": query}
        if folder:
            out["folder"] = folder
        return out

    def functions(self) -> list[dict]:
        return [function_spec(
            "find_files",
            "List files whose names contain some text (without opening them). Use when the user "
            "asks where a file is or which files exist.",
            {
                "query": {"type": "string", "description": "Text the file name contains."},
                "folder": {"type": "string", "description": "Optional folder name (e.g. Documents)."},
            },
            ["query"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        query = str(arguments.get("query", "")).strip()
        if not query:
            return None
        folder = str(arguments.get("folder", "") or "").strip()
        if not folder:
            query, parsed_folder = self._split_folder(query)
            folder = parsed_folder or ""
        out = {"query": query}
        if folder:
            out["folder"] = folder
        return out

    @staticmethod
    def _select_dirs(dirs: list[Path], folder: str | None) -> list[Path]:
        if not folder:
            return dirs
        want = folder.lower().strip()
        narrowed = [d for d in dirs if d.name.lower() == want or want in d.name.lower()]
        if narrowed:
            return narrowed
        # Also allow a subfolder directly inside an allowed directory (e.g. allow_read = ["~"]).
        sub = [d / folder for d in dirs if (d / folder).is_dir()]
        return sub or dirs

    def run(self, args: dict) -> ToolResult:
        query = args["query"].lower()
        folder = args.get("folder")
        dirs = self.permissions.allow_read_dirs()
        if not dirs:
            return ToolResult(
                False,
                "I'm not allowed to search any folders yet. Add one under "
                "[filesystem] allow_read in config/permissions.toml (e.g. "
                "allow_read = [\"C:/Users/you/Documents\"]).",
            )
        search_dirs = self._select_dirs(dirs, folder)

        hits: list[str] = []
        scanned = 0
        deadline = time.monotonic() + _MAX_SECS
        timed_out = False
        for base in search_dirs:
            for root, subdirs, files in os.walk(base):
                subdirs[:] = [d for d in subdirs if d not in _SKIP_DIRS]
                for fname in files:
                    scanned += 1
                    if query in fname.lower():
                        hits.append(os.path.join(root, fname))
                        if len(hits) >= _MAX_RESULTS:
                            break
                    if scanned % 1024 == 0 and time.monotonic() > deadline:
                        timed_out = True
                        break
                if len(hits) >= _MAX_RESULTS or scanned >= _MAX_SCANNED or timed_out:
                    break
            if len(hits) >= _MAX_RESULTS or scanned >= _MAX_SCANNED or timed_out:
                break

        if not hits:
            where = ", ".join(str(d) for d in search_dirs)
            note = " (search timed out before finishing)" if timed_out else ""
            return ToolResult(True, f"No files matching \"{args['query']}\" in: {where}.{note}")

        shown = "\n".join(f"  {h}" for h in hits)
        more = " (showing first 25)" if len(hits) >= _MAX_RESULTS else ""
        return ToolResult(True, f"Found {len(hits)} match(es){more}:\n{shown}",
                          {"count": len(hits), "paths": hits})
