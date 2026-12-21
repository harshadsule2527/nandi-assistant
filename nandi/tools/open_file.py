"""Open file tool: find a file or folder by name and open it in its default app.

Searches only the folders in ``[filesystem] allow_read`` (and ``allow_write``)
in config/permissions.toml, ranks matches by name similarity (then by most
recently modified), and opens the best one. Programs and scripts (.exe, .bat,
.ps1, shortcuts, ...) are never opened this way: opening a document can't run
code, opening those can. Understands:
    "open the file budget.xlsx"
    "open report.pdf"
    "open my downloads folder"
and, through the model, anything like "open my resume" or "show me last
month's budget spreadsheet".
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Callable

from .app_launch import default_launcher
from .base import Tool, ToolResult, function_spec
from .fuzzy import normalize, score
from .permissions import Permissions

# Never open these: they run code instead of showing a document.
BLOCKED_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".ps2", ".psd1", ".ps1xml",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp", ".scr", ".pif",
    ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw", ".msc", ".chm",
    ".msix", ".appx", ".iso", ".vhd", ".vhdx", ".docm", ".xlsm", ".pptm", ".xll",
    ".sct", ".library-ms", ".search-ms", ".diagcab",
    ".appref-ms", ".application", ".gadget", ".inf", ".sys", ".dll",
}

# Words in a request that describe the file type rather than its name.
_TYPE_WORDS = {
    "pdf": {".pdf"},
    "word": {".doc", ".docx"}, "doc": {".doc", ".docx"}, "docx": {".docx"},
    "excel": {".xls", ".xlsx", ".csv"}, "spreadsheet": {".xls", ".xlsx", ".csv", ".ods"},
    "sheet": {".xls", ".xlsx", ".csv"}, "csv": {".csv"}, "xlsx": {".xlsx"},
    "powerpoint": {".ppt", ".pptx"}, "presentation": {".ppt", ".pptx"},
    "slides": {".ppt", ".pptx"}, "deck": {".ppt", ".pptx"},
    "photo": {".jpg", ".jpeg", ".png", ".heic", ".webp"}, "picture": {".jpg", ".jpeg", ".png", ".heic", ".webp"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}, "screenshot": {".png", ".jpg"},
    "video": {".mp4", ".mkv", ".mov", ".avi"}, "movie": {".mp4", ".mkv", ".mov", ".avi"},
    "song": {".mp3", ".wav", ".flac", ".m4a"}, "music": {".mp3", ".wav", ".flac", ".m4a"},
    "text": {".txt", ".md"}, "notes": {".txt", ".md"},
    "folder": {"<dir>"}, "directory": {"<dir>"},
}
_FILLER = {"the", "my", "a", "an", "file", "document", "please", "open", "show", "me", "named",
           "called", "from", "last", "this", "that", "month", "week", "year", "recent", "latest", "of"}
_SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", "appdata", "$recycle.bin",
              "system volume information", "windowsapps", "program files", "program files (x86)",
              "steamlibrary", "xboxgames", ".cache", "site-packages"}
_KNOWN_FOLDERS = ("desktop", "documents", "downloads", "pictures", "music", "videos")

_MATCH_RE = re.compile(
    r"^\s*open\s+(?:the\s+|my\s+)?(?:(?:file|document|folder)\s+(?P<q1>.+?)"
    r"|(?P<q2>[^\s]+\.[A-Za-z0-9]{1,5})|(?P<q3>(?:desktop|documents|downloads|pictures|music|videos))"
    r"(?:\s+folder)?)\s*[.!?]?\s*$",
    re.IGNORECASE,
)

_MAX_SCANNED = 150_000
_TIME_BUDGET = 5.0  # seconds
_MIN_SCORE = 70.0


def parse_query(query: str) -> tuple[str, set[str]]:
    """Split a request into (name words, wanted extensions)."""
    words = normalize(query.replace(".", " . ")).split()
    exts: set[str] = set()
    m = re.search(r"\.([A-Za-z0-9]{1,5})\s*$", query.strip())
    if m:
        exts.add("." + m.group(1).lower())
    name_words = []
    for w in words:
        if w in _TYPE_WORDS:
            exts |= _TYPE_WORDS[w]
        elif w not in _FILLER:
            name_words.append(w)
    if m and name_words and name_words[-1] == m.group(1).lower():
        name_words.pop()  # "budget.xlsx" -> name "budget"
    return " ".join(name_words), exts


class OpenFileTool(Tool):
    name = "open_file"
    description = "Find a file or folder by name in permitted folders and open it."
    confirm_action = None  # opening a document is read-only

    def __init__(self, permissions: Permissions, opener: Callable[[str], None] | None = None):
        self.permissions = permissions
        self.opener = opener or default_launcher

    def match(self, text: str) -> dict | None:
        if "file explorer" in text.lower():
            return None  # that's the app
        m = _MATCH_RE.match(text)
        if not m:
            return None
        query = (m.group("q1") or m.group("q2") or m.group("q3") or "").strip().strip('"\'')
        return {"query": query} if query else None

    def functions(self) -> list[dict]:
        return [function_spec(
            "open_file",
            "Find a file or folder in the user's folders by (part of) its name and open it in its "
            "default app. Use for documents, PDFs, spreadsheets, photos, videos, folders.",
            {"query": {"type": "string",
                       "description": "Name or description of the file, e.g. 'resume pdf' or 'budget spreadsheet'."}},
            ["query"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        query = str(arguments.get("query", "")).strip()
        return {"query": query} if query else None

    # -- search -------------------------------------------------------------------

    def search(self, query: str, limit: int = 5) -> list[tuple[float, float, Path]]:
        """Ranked (score, mtime, path) candidates for ``query``."""
        name, exts = parse_query(query)
        want_dir = "<dir>" in exts
        file_exts = exts - {"<dir>"}
        if not name and not exts:
            return []
        dirs = self.permissions.allow_read_dirs()
        hits: list[tuple[float, float, Path]] = []
        scanned, start = 0, time.monotonic()
        for base in dirs:
            for root, subdirs, files in os.walk(base):
                subdirs[:] = [d for d in subdirs if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
                candidates = [] if file_exts else [(d, True) for d in subdirs]
                if not want_dir:
                    candidates += [(f, False) for f in files]
                for entry, is_dir in candidates:
                    scanned += 1
                    path = Path(root) / entry
                    ext = "" if is_dir else path.suffix.lower()
                    if ext in BLOCKED_EXTENSIONS:
                        continue
                    if file_exts and ext not in file_exts:
                        continue
                    s = score(name, normalize(path.stem if not is_dir else entry)) if name else 75.0
                    if s >= _MIN_SCORE:
                        try:
                            resolved = path.resolve()
                            if not self.permissions.is_read_allowed(resolved):
                                continue
                            if not is_dir and resolved.suffix.lower() in BLOCKED_EXTENSIONS:
                                continue
                            mtime = resolved.stat().st_mtime
                        except OSError:
                            continue
                        hits.append((s, mtime, path))
                if scanned >= _MAX_SCANNED or time.monotonic() - start > _TIME_BUDGET:
                    break
            if scanned >= _MAX_SCANNED or time.monotonic() - start > _TIME_BUDGET:
                break
        hits.sort(key=lambda h: (round(h[0]), h[1]), reverse=True)
        return hits[:limit]

    def _known_folder(self, query: str) -> Path | None:
        q = normalize(query).removesuffix(" folder").removeprefix("my ").strip()
        if q in _KNOWN_FOLDERS:
            # OneDrive often redirects Desktop/Documents/Pictures.
            for p in (Path.home() / q.capitalize(), Path.home() / "OneDrive" / q.capitalize()):
                if p.exists() and self.permissions.is_read_allowed(p):
                    return p
        return None

    def validate(self, args: dict) -> ToolResult | None:
        if not self.permissions.allow_read_dirs():
            return ToolResult(False, "I'm not allowed to look in any folders yet. Add some under "
                                     "[filesystem] allow_read in config/permissions.toml.")
        return None

    def describe(self, args: dict) -> str:
        return f"open \"{args['query']}\""

    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        query = args["query"]
        direct = Path(query).expanduser()
        if direct.is_absolute() and direct.exists():
            if not self.permissions.is_read_allowed(direct):
                return ToolResult(False, f"I'm not allowed to open things in {direct.parent}.")
            target, others = direct, []
        else:
            known = self._known_folder(query)
            if known is not None:
                target, others = known, []
            else:
                hits = self.search(query)
                if not hits:
                    return ToolResult(False, f"I couldn't find anything matching \"{query}\" in your folders.")
                target, others = hits[0][2], [h[2] for h in hits[1:]]
        try:
            resolved = target.resolve()
        except OSError as exc:
            return ToolResult(False, f"I couldn't inspect {target.name}: {exc}")
        if not self.permissions.is_read_allowed(resolved):
            return ToolResult(False, f"I'm not allowed to open things in {resolved.parent}.")
        if target.suffix.lower() in BLOCKED_EXTENSIONS or resolved.suffix.lower() in BLOCKED_EXTENSIONS:
            return ToolResult(False, f"{target.name} is a program or script; I only open documents and folders.")
        try:
            self.opener(str(resolved))
        except OSError as exc:
            return ToolResult(False, f"I found {target.name} but couldn't open it: {exc}")
        msg = f"Opening {target.name} from {target.parent}."
        if others:
            msg += f" (Also found: {', '.join(p.name for p in others[:3])}.)"
        return ToolResult(True, msg, {"path": str(resolved), "others": [str(p) for p in others]})
