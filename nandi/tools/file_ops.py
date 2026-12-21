"""File operations: create folders, copy, move/rename, delete (to Recycle Bin).

Bounded by the permission gate: Nandi only changes things inside ``[filesystem]
allow_write`` dirs (copy sources may also come from ``allow_read``). Relative
paths resolve against the FIRST allow_write dir, so "create folder drafts"
works by voice. Safety rules, enforced in code:
  - nothing is ever overwritten (copy/move refuse an existing destination);
  - delete goes to the Recycle Bin via ``send2trash``, never a hard delete;
  - an allow_write root itself can't be moved or deleted.
Move and delete are on the default confirmation list. Understands:
    "create folder drafts"
    "copy report.pdf to archive"
    "move notes.txt to archive"     /  "rename draft.txt to final.txt"
    "delete old.txt"
Quote paths that contain " to ": copy "to do.txt" to archive
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from .base import Tool, ToolResult, function_spec
from .permissions import Permissions

_P = r'(?:"[^"]+"|.+?)'  # a path: quoted, or the shortest run of text
_KIND = r"(?:the\s+)?(?:file\s+|folder\s+|directory\s+)?"

_PATTERNS = [
    ("mkdir", re.compile(
        rf"^\s*(?:create|make)\s+(?:a\s+)?(?:new\s+)?(?:folder|directory)\s+(?:named\s+|called\s+)?(?P<dst>{_P})\s*[.!?]?\s*$",
        re.IGNORECASE)),
    ("copy", re.compile(
        rf"^\s*copy\s+{_KIND}(?P<src>{_P})\s+(?:to|into)\s+(?P<dst>{_P})\s*[.!?]?\s*$", re.IGNORECASE)),
    ("move", re.compile(
        rf"^\s*(?:move|rename)\s+{_KIND}(?P<src>{_P})\s+(?:to|into|as)\s+(?P<dst>{_P})\s*[.!?]?\s*$",
        re.IGNORECASE)),
    ("delete", re.compile(
        rf"^\s*(?:delete|trash|remove)\s+{_KIND}(?P<src>{_P})\s*[.!?]?\s*$", re.IGNORECASE)),
]


def _trash(path: Path) -> None:
    from send2trash import send2trash  # optional dep: pip install -e ".[control]"
    send2trash(str(path))


def _have_send2trash() -> bool:
    try:
        import send2trash  # noqa: F401
        return True
    except ImportError:
        return False


class FileOpsTool(Tool):
    name = "file_ops"
    description = "Create folders, copy, move/rename and delete files in permitted dirs."

    def __init__(self, permissions: Permissions):
        self.permissions = permissions

    def match(self, text: str) -> dict | None:
        for op, pattern in _PATTERNS:
            m = pattern.match(text)
            if m:
                args = {"op": op}
                if text.strip().lower().startswith("rename"):
                    args["rename"] = True
                for key in ("src", "dst"):
                    if key in m.groupdict() and m.group(key):
                        args[key] = m.group(key).strip().strip('"\'')
                return args
        return None

    def confirm_action_for(self, args: dict) -> str | None:
        return args["op"]  # "mkdir" | "copy" | "move" | "delete"

    def functions(self) -> list[dict]:
        return [function_spec(
            "file_operation",
            "Create a folder, or copy, move, rename or delete (to the Recycle Bin) a file or folder. "
            "Relative paths are inside the user's Nandi folder. Moves and deletes are confirmed with the user.",
            {
                "operation": {"type": "string", "enum": ["create_folder", "copy", "move", "rename", "delete"]},
                "path": {"type": "string", "description": "The file/folder to act on (for create_folder: the new folder)."},
                "destination": {"type": "string", "description": "Target path or new name (copy/move/rename only)."},
            },
            ["operation", "path"],
        )]

    def args_for(self, function: str, arguments: dict) -> dict | None:
        op = str(arguments.get("operation", "")).lower().replace(" ", "_")
        path = str(arguments.get("path", "")).strip().strip('"\'')
        dest = str(arguments.get("destination", "") or "").strip().strip('"\'')
        if not path:
            return None
        if op in ("create_folder", "mkdir"):
            return {"op": "mkdir", "dst": path}
        if op == "delete":
            return {"op": "delete", "src": path}
        if op in ("copy", "move", "rename") and dest:
            args = {"op": "copy" if op == "copy" else "move", "src": path, "dst": dest}
            if op == "rename":
                args["rename"] = True
            return args
        return None

    # -- path planning ----------------------------------------------------------

    def _resolve(self, raw: str) -> Path | None:
        p = Path(raw).expanduser()
        if p.is_absolute():
            return p.resolve()
        bases = self.permissions.allow_write_dirs()
        return (bases[0] / p).resolve() if bases else None

    def _is_root(self, path: Path) -> bool:
        return any(path == b.resolve() for b in self.permissions.allow_write_dirs())

    def _plan(self, args: dict) -> tuple[Path | None, Path | None, ToolResult | None]:
        """Resolve (src, final_dst) for ``args``, or a failed result explaining why not."""
        if not self.permissions.allow_write_dirs():
            return None, None, ToolResult(
                False, "I'm not allowed to change files in any folder yet. Add one under "
                       "[filesystem] allow_write in config/permissions.toml.")
        op = args["op"]
        src = self._resolve(args["src"]) if "src" in args else None
        dst = self._resolve(args["dst"]) if "dst" in args else None

        if src is not None:
            if not src.exists():
                return None, None, ToolResult(False, f"I can't find \"{args['src']}\".")
            readable = self.permissions.is_read_allowed(src)
            if (op == "copy" and not readable) or (op != "copy" and not self.permissions.is_write_allowed(src)):
                return None, None, ToolResult(False, f"I'm not allowed to touch {src}.")
            if op in ("move", "delete") and self._is_root(src):
                return None, None, ToolResult(False, f"{src} is a permitted root folder; I won't {op} it.")

        if dst is not None:
            if args.get("rename") and src is not None and len(Path(args["dst"]).parts) == 1:
                dst = src.parent / args["dst"]  # "rename a.txt to b.txt" stays in a.txt's folder
            elif src is not None and dst.is_dir():
                dst = dst / src.name  # "copy x to <folder>" lands inside the folder
            if not self.permissions.is_write_allowed(dst):
                return None, None, ToolResult(False, f"I'm not allowed to write to {dst}.")
            if dst.exists():
                return None, None, ToolResult(False, f"{dst} already exists; I don't overwrite things.")
            if src is not None and not dst.parent.exists():
                return None, None, ToolResult(False, f"The folder {dst.parent} doesn't exist.")

        if op == "delete" and not _have_send2trash():
            return None, None, ToolResult(
                False, "Deleting needs the send2trash package so files go to the Recycle Bin: "
                       "pip install -e \".[control]\"")
        return src, dst, None

    # -- Tool interface ---------------------------------------------------------

    def validate(self, args: dict) -> ToolResult | None:
        return self._plan(args)[2]

    def describe(self, args: dict) -> str:
        src, dst, _ = self._plan(args)
        op = args["op"]
        if op == "mkdir":
            return f"create the folder {dst}"
        if op == "delete":
            return f"move {src} to the Recycle Bin"
        return f"{op} {src} to {dst}"

    def _has_disallowed_symlink(self, src: Path) -> Path | None:
        """Return the first symlink inside ``src`` whose target escapes ``allow_read``."""
        import os
        for root, dirs, files in os.walk(src, followlinks=False):
            root_path = Path(root)
            for name in (*dirs, *files):
                p = root_path / name
                if p.is_symlink():
                    try:
                        if not self.permissions.is_read_allowed(p.resolve()):
                            return p
                    except OSError:
                        return p
        return None

    def run(self, args: dict) -> ToolResult:
        src, dst, err = self._plan(args)
        if err is not None:
            return err
        op = args["op"]
        try:
            if op == "mkdir":
                dst.mkdir(parents=True)
                return ToolResult(True, f"Created the folder {dst}.", {"path": str(dst)})
            if op == "copy":
                if src.is_dir():
                    bad = self._has_disallowed_symlink(src)
                    if bad is not None:
                        return ToolResult(
                            False, f"I won't copy {src.name}: it contains a link ({bad.name}) pointing outside permitted folders.")
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
                return ToolResult(True, f"Copied {src.name} to {dst}.", {"path": str(dst)})
            if op == "move":
                shutil.move(str(src), str(dst))
                return ToolResult(True, f"Moved {src.name} to {dst}.", {"path": str(dst)})
            _trash(src)
            return ToolResult(True, f"Moved {src.name} to the Recycle Bin.", {"path": str(src)})
        except (OSError, shutil.Error) as exc:
            return ToolResult(False, f"That didn't work: {exc}")
