"""Permission gate (deny-by-default), loaded from config/permissions.toml."""

from __future__ import annotations

import tomllib
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("leo.tools.permissions")


class Permissions:
    def __init__(self, data: dict, root: Path):
        self._d = data
        self.root = root

    def allow_read_dirs(self) -> list[Path]:
        raw = (self._d.get("filesystem", {}) or {}).get("allow_read", []) or []
        out: list[Path] = []
        for entry in raw:
            p = Path(entry).expanduser()
            out.append(p if p.is_absolute() else (self.root / p))
        return [p for p in out if p.exists()]

    def is_read_allowed(self, path: Path) -> bool:
        path = path.resolve()
        for base in self.allow_read_dirs():
            try:
                path.relative_to(base.resolve())
                return True
            except ValueError:
                continue
        return False

    def requires_confirmation(self, action: str | None) -> bool:
        if not action:
            return False
        return action in ((self._d.get("confirmation", {}) or {}).get("require_for", []) or [])


def load_permissions(config) -> Permissions:
    path = config.root / "config" / "permissions.toml"
    data: dict = {}
    if path.exists():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    else:
        log.warning("permissions.toml not found; everything denied by default.")
    return Permissions(data, config.root)
