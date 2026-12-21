"""Write document tool: save text Nandi composes to a file and open it in an app.

For requests like "draft a love letter in Notepad" or "jot down a shopping
list": the model writes the content, this tool saves it as a new file in
Nandi's documents folder (``[filesystem] documents_dir``, default
~/Documents/Nandi) and opens it, in Notepad by default or in the app you name.

Safety: the file name is reduced to a bare name inside the documents folder,
an existing file is never overwritten (a " (2)" suffix is added instead),
types Windows runs on double-click (.exe, .bat, .vbs, ...) can't be written,
and the file is always opened with an editor, never "run" (so a .py file
opens as text instead of executing).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .app_index import AppIndex
from .base import Tool, ToolResult, function_spec
from .permissions import Permissions

# Types that Windows runs on double-click. Code like .py/.js/.ps1 is fine to
# write: Nandi always opens what it writes in a safe editor (never an interpreter/shell).
WRITE_BLOCKED = {".exe", ".com", ".scr", ".pif", ".msi", ".msp", ".lnk", ".url", ".reg", ".hta",
                 ".cpl", ".bat", ".cmd", ".vbs", ".vbe", ".wsf", ".wsh", ".jse", ".jar", ".dll", ".sys",
                 ".appref-ms", ".application", ".gadget", ".inf", ".msc", ".chm", ".msix", ".appx",
                 ".iso", ".vhd", ".vhdx", ".sct", ".library-ms", ".search-ms", ".diagcab"}

# Apps that execute scripts or commands rather than editing documents.
_BLOCKED_OPENERS = frozenset({
    "python", "pythonw", "py", "cmd", "command prompt", "powershell", "pwsh",
    "windows powershell", "wscript", "cscript", "mshta", "node", "deno", "bun",
    "bash", "sh", "wsl", "git bash", "perl", "ruby", "php", "java", "javaw",
    "regedit", "rundll32", "msiexec", "terminal", "windows terminal", "wt",
    "explorer", "file explorer", "conhost",
})
_RESERVED_DEVICES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_FENCE = re.compile(r"^\s*```[\w+-]*\s*\n(?P<body>.*?)\n\s*```\s*$", re.DOTALL)


def _is_blocked_opener(name_or_path: str | None) -> bool:
    if not name_or_path:
        return False
    low = str(name_or_path).strip().lower()
    if low in _BLOCKED_OPENERS:
        return True
    p = Path(low)
    if p.stem in _BLOCKED_OPENERS or p.name in _BLOCKED_OPENERS:
        return True
    if p.suffix in {".bat", ".cmd", ".ps1", ".vbs", ".js", ".py", ".pyw", ".msc"}:
        return True
    return False


def _safe_filename(raw: str) -> str:
    name = Path(str(raw).replace("\\", "/")).name  # drop any folders the model added
    name = _BAD_CHARS.sub("_", name).strip(" .") or "note"
    p = Path(name)
    stem = p.stem
    suffix = p.suffix or ".txt"
    if stem.lower() in _RESERVED_DEVICES:
        stem = f"{stem}_file"
    name = f"{stem}{suffix}"
    return name[:120]


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"too many files named like {path.name}")


def _open_in(app_target: str | None, path: Path) -> None:
    """Open ``path`` in an app that accepts a file argument (default Notepad)."""
    if sys.platform != "win32":
        subprocess.Popen(["xdg-open" if sys.platform != "darwin" else "open", str(path)])
        return
    if app_target and app_target.lower().endswith(".lnk"):
        os.startfile(app_target, "open", f'"{path}"')
    elif app_target and app_target.lower().endswith(".exe"):
        subprocess.Popen([app_target, str(path)])
    else:
        subprocess.Popen(["notepad.exe", str(path)])


class WriteDocumentTool(Tool):
    name = "write_document"
    description = "Write composed text to a new file and open it."
    confirm_action = None  # creates a NEW file in Nandi's own folder; never overwrites

    def __init__(self, permissions: Permissions, index: AppIndex | None = None,
                 opener: Callable[[str | None, Path], None] | None = None):
        self.permissions = permissions
        self.index = index
        self.opener = opener or _open_in

    def match(self, text: str) -> dict | None:
        return None  # needs the model to compose the content

    def functions(self) -> list[dict]:
        return [function_spec(
            "write_document",
            "Compose text (a letter, note, list, essay, code...) and save it as a new file, then open "
            "it so the user sees it. Use this whenever the user asks you to write or draft something "
            "in Notepad, Word or another app, or to save/jot down text. Put the FULL text in content.",
            {
                "filename": {"type": "string", "description": "Short file name with extension, e.g. love_letter.txt"},
                "content": {"type": "string", "description": "The complete text to write."},
                "open_with": {"type": "string", "description": "App to open it in (default Notepad)."},
            },
            ["filename", "content"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        content = arguments.get("content")
        if not isinstance(content, str) or not content.strip():
            return None
        fence = _FENCE.match(content)
        if fence:
            content = fence.group("body")
        open_with = arguments.get("open_with")
        return {"filename": _safe_filename(arguments.get("filename") or "note.txt"),
                "content": content.strip() + "\n",
                "open_with": str(open_with).strip() if open_with else None}

    def validate(self, args: dict) -> ToolResult | None:
        filename = _safe_filename(args.get("filename") or "note.txt")
        if Path(filename).suffix.lower() in WRITE_BLOCKED:
            return ToolResult(False, f"I won't write program or script files like {filename}.")
        open_with = args.get("open_with")
        if _is_blocked_opener(open_with):
            return ToolResult(False, f"I only open documents in a text editor, not {open_with}.")
        if open_with and self.index is not None and "notepad" not in open_with.lower():
            entry = self.index.find(open_with)
            if entry is not None:
                target = self.index.launch_target_for_file(entry)
                if _is_blocked_opener(entry.name) or _is_blocked_opener(target):
                    return ToolResult(False, f"I only open documents in a text editor, not {entry.name}.")
        return None

    def describe(self, args: dict) -> str:
        return f"write {_safe_filename(args.get('filename') or 'note.txt')}"

    def _app_target(self, open_with: str | None) -> tuple[str | None, str]:
        """(target that accepts a file, app display name)."""
        if not open_with or "notepad" in open_with.lower() or self.index is None:
            return None, "Notepad"
        if _is_blocked_opener(open_with):
            return None, "Notepad"
        entry = self.index.find(open_with)
        if entry is None or self.index.is_denied(entry.name) or _is_blocked_opener(entry.name):
            return None, "Notepad"
        target = self.index.launch_target_for_file(entry)
        if not target or _is_blocked_opener(target):
            return None, "Notepad"
        return target, entry.name

    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        filename = _safe_filename(args.get("filename") or "note.txt")
        folder = self.permissions.documents_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = _unique(folder / filename)
            path.write_text(args["content"], encoding="utf-8")
        except OSError as exc:
            return ToolResult(False, f"I couldn't save the file: {exc}")
        target, app_name = self._app_target(args.get("open_with"))
        try:
            self.opener(target, path)
        except OSError as exc:
            return ToolResult(True, f"I saved {path.name} in {folder} but couldn't open it: {exc}",
                              {"path": str(path)})
        note = ""
        if args.get("open_with") and app_name == "Notepad" and "notepad" not in args["open_with"].lower():
            note = f" (I couldn't open it in {args['open_with']}, so I used Notepad.)"
        return ToolResult(True, f"I wrote {path.name} in {folder} and opened it in {app_name}.{note}",
                          {"path": str(path), "app": app_name})
