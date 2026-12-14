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
# write: Nandi always opens what it writes in an editor.
WRITE_BLOCKED = {".exe", ".com", ".scr", ".pif", ".msi", ".msp", ".lnk", ".url", ".reg", ".hta",
                 ".cpl", ".bat", ".cmd", ".vbs", ".vbe", ".wsf", ".wsh", ".jse", ".jar", ".dll", ".sys",
                 ".appref-ms", ".application", ".gadget", ".inf"}

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_FENCE = re.compile(r"^\s*```[\w+-]*\s*\n(?P<body>.*?)\n\s*```\s*$", re.DOTALL)


def _safe_filename(raw: str) -> str:
    name = Path(str(raw).replace("\\", "/")).name  # drop any folders the model added
    name = _BAD_CHARS.sub("_", name).strip(" .") or "note"
    if not Path(name).suffix:
        name += ".txt"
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
        if Path(args["filename"]).suffix.lower() in WRITE_BLOCKED:
            return ToolResult(False, f"I won't write program or script files like {args['filename']}.")
        return None

    def describe(self, args: dict) -> str:
        return f"write {args['filename']}"

    def _app_target(self, open_with: str | None) -> tuple[str | None, str]:
        """(target that accepts a file, app display name)."""
        if not open_with or "notepad" in open_with.lower() or self.index is None:
            return None, "Notepad"
        entry = self.index.find(open_with)
        if entry is None or self.index.is_denied(entry.name):
            return None, "Notepad"
        target = self.index.launch_target_for_file(entry)
        return (target, entry.name) if target else (None, "Notepad")

    def run(self, args: dict) -> ToolResult:
        invalid = self.validate(args)
        if invalid is not None:
            return invalid
        folder = self.permissions.documents_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = _unique(folder / args["filename"])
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
