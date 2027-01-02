"""Permission gate (deny-by-default), loaded from config/permissions.toml."""

from __future__ import annotations

import difflib
import shlex
import tomllib
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("nandi.tools.permissions")

MCP_CALL = "mcp_call"  # action class of an MCP tool call that needs your yes
CLICK_RISKY = "click_risky"  # a desktop click on Delete / Send / Buy / OK ... (desktop_click)
# Action classes that ask whatever [confirmation] require_for says.
ALWAYS_CONFIRM = frozenset({MCP_CALL, CLICK_RISKY, "desktop_write", "browser_profile",
                            "screen_capture", "reply_preferences", "project_change", "correct_memory",
                            "routine_change", "work_change", "check_in_change", "personal_change",
                            "personal_advice", "plan_change", "plan_advice", "document_change", "document_answer",
                            "document_vision", "workspace_change", "organizer_review", "workflow_change"})


def split_command(command: str) -> list[str]:
    """Split a command line into tokens (Windows-friendly: keeps backslashes)."""
    return [t.strip('"') for t in shlex.split(command, posix=False)]


def closest_name(spoken: str, names) -> str | None:
    """Match a spoken name to an allow-listed one, tolerating STT slips
    ("note pad" -> "notepad")."""
    names = list(names)
    key = spoken.lower().strip()
    if key in names:
        return key
    squashed = key.replace(" ", "")
    for name in names:
        if name.replace(" ", "") == squashed:
            return name
    close = difflib.get_close_matches(key, names, n=1, cutoff=0.8)
    return close[0] if close else None


class Permissions:
    def __init__(self, data: dict, root: Path):
        self._d = data
        self.root = root

    def _section(self, name: str) -> dict:
        return self._d.get(name, {}) or {}

    def configured_dirs(self, key: str) -> list[Path]:
        """Expand configured paths without probing drives or following links."""
        raw = self._section("filesystem").get(key, []) or []
        out: list[Path] = []
        for entry in raw:
            p = Path(entry).expanduser()
            out.append(p if p.is_absolute() else (self.root / p))
        return out

    def _dirs(self, key: str) -> list[Path]:
        return [p for p in self.configured_dirs(key) if p.exists()]

    @staticmethod
    def _within(path: Path, bases: list[Path]) -> bool:
        try:
            resolved = path.resolve()
        except OSError:
            return False
        for base in bases:
            try:
                resolved.relative_to(base.resolve())
                return True
            except (ValueError, OSError):
                continue
        return False

    @staticmethod
    def _dedup_dirs(paths: list[Path]) -> list[Path]:
        """Deduplicate directories and drop paths already covered by a parent in the list."""
        resolved: list[tuple[Path, Path]] = []
        for p in paths:
            try:
                rp = p.resolve()
            except OSError:
                continue
            if any(rp == existing for _, existing in resolved):
                continue
            resolved.append((p, rp))
        out: list[Path] = []
        for orig, rp in resolved:
            if any(rp != other and rp.is_relative_to(other) for _, other in resolved):
                continue
            out.append(orig)
        return out

    def allow_read_dirs(self) -> list[Path]:
        # Anywhere Nandi may write, it may also read.
        return self._dedup_dirs(self._dirs("allow_read") + self._dirs("allow_write"))

    def allow_write_dirs(self) -> list[Path]:
        return self._dirs("allow_write")

    def is_read_allowed(self, path: Path) -> bool:
        return self._within(path, self.allow_read_dirs())

    def is_write_allowed(self, path: Path) -> bool:
        return self._within(path, self.allow_write_dirs())

    def allowed_apps(self) -> dict[str, str]:
        """Your own app names/nicknames (lower-case) -> executable, shortcut, or URI."""
        apps = self._section("apps").get("allow", {}) or {}
        return {str(k).lower(): str(v) for k, v in apps.items()}

    def denied_apps(self) -> list[str]:
        """App names Nandi must never open."""
        return [str(n) for n in (self._section("apps").get("deny", []) or [])]

    def documents_dir(self) -> Path:
        """Where Nandi writes documents it composes (created on demand)."""
        raw = self._section("filesystem").get("documents_dir") or "~/Documents/Nandi"
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (self.root / p)

    def coding_repos(self) -> dict[str, dict]:
        """Spoken repo name -> {"path": Path, "test_cmd": str | None}.

        Entries are either a path string or a table with ``path`` and an
        optional ``test_cmd`` the coding agent runs after each edit.
        """
        out: dict[str, dict] = {}
        for name, entry in (self._section("coding").get("repos", {}) or {}).items():
            if isinstance(entry, str):
                entry = {"path": entry}
            p = Path(str(entry.get("path", ""))).expanduser()
            out[str(name).lower()] = {
                "path": p if p.is_absolute() else (self.root / p),
                "test_cmd": (entry.get("test_cmd") or "").replace("{root}", self.root.as_posix()) or None,
            }
        return out

    def allowed_commands(self) -> list[str]:
        return [str(c) for c in (self._section("commands").get("allow", []) or [])]

    def is_command_allowed(self, command: str) -> bool:
        """True if ``command`` starts with an allow-listed command prefix.

        Prefixes compare whole tokens, case-insensitively: allowing
        ``"git status"`` permits ``git status -s`` but not ``git push``.
        """
        try:
            tokens = [t.lower() for t in split_command(command)]
        except ValueError:
            return False
        for entry in self._section("commands").get("allow", []) or []:
            try:
                prefix = [t.lower() for t in split_command(str(entry))]
            except ValueError:
                log.warning("ignoring malformed command allow entry: %r", entry)
                continue
            if prefix and tokens[:len(prefix)] == prefix:
                return True
        return False

    def requires_confirmation(self, action: str | None) -> bool:
        if not action:
            return False
        if action in ALWAYS_CONFIRM:
            # MCP tools decide per tool (``no_confirm`` in [mcp.servers.*]); the ones that
            # ask, always ask, whatever [confirmation] says. So does a click on something
            # that deletes, sends, buys or agrees (desktop_click).
            return True
        return action in (self._section("confirmation").get("require_for", []) or [])

    def mcp_servers(self) -> dict:
        """Raw ``[mcp.servers]`` tables (parsed by ``nandi.mcp_client.config``)."""
        return self._section("mcp").get("servers", {}) or {}


def load_permissions(config) -> Permissions:
    path = config.root / "config" / "permissions.toml"
    data: dict = {}
    if path.exists():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    else:
        log.warning("permissions.toml not found; everything denied by default.")
    return Permissions(data, config.root)
