"""Health checks: small, deterministic probes of what Nandi depends on.

Each check returns a status and one human-readable line:

    ok    working
    warn  degraded, Nandi still works (slow, low disk, some failing turns)
    fail  broken, a feature is down (Ollama unreachable, DB corrupt)

Checks only observe. Fixing things is the watchdog's job.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tomllib
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

OK, WARN, FAIL = "ok", "warn", "fail"
_RANK = {OK: 0, WARN: 1, FAIL: 2}


def worst(statuses) -> str:
    return max(statuses, key=lambda s: _RANK.get(s, 2), default=OK)


@dataclass
class CheckResult:
    name: str
    status: str
    detail: str
    duration_ms: float = 0.0

    def as_dict(self) -> dict:
        return {"name": self.name, "status": self.status, "detail": self.detail,
                "duration_ms": round(self.duration_ms, 1)}


class HealthCheck(ABC):
    name: str = "check"

    @abstractmethod
    def run(self) -> tuple[str, str]:
        """Return (status, detail)."""


def _http_json(url: str, timeout: float) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class OllamaCheck(HealthCheck):
    """Ollama answers and the configured model is pulled.

    Warns (doesn't fail) when the heavy model isn't pulled, since Nandi then falls
    back to the resident model, and when the chat model is an Ollama cloud
    model, since conversations then leave the machine.
    """

    name = "ollama"

    def __init__(self, host: str, model: str, fetch: Callable[[str, float], dict] = _http_json,
                 timeout: float = 3.0, heavy_model: str | None = None, vision_model: str | None = None):
        from ..models.hosts import LocalEndpoint

        self._endpoint = LocalEndpoint(host)
        self.model = model
        self.heavy_model = heavy_model
        self.vision_model = vision_model
        self._fetch = fetch
        self.timeout = timeout

    @staticmethod
    def _pulled(model: str, names: set[str]) -> bool:
        return model in names or (":" not in model and f"{model}:latest" in names)

    def run(self) -> tuple[str, str]:
        from ..models.ollama_backend import is_cloud_model

        try:
            tags = self._fetch(f"{self._endpoint.url}/api/tags", self.timeout)
        except Exception as exc:  # noqa: BLE001
            reason = getattr(exc, "reason", None) or exc  # URLError wraps the socket error
            return FAIL, f"not reachable at {self._endpoint.configured} ({reason})"
        names = {m.get("name", "") for m in tags.get("models", [])} | \
                {m.get("model", "") for m in tags.get("models", [])}
        if not self._pulled(self.model, names):
            return FAIL, f"model {self.model} is not pulled (run: ollama pull {self.model})"
        if is_cloud_model(self.model):
            return WARN, (f"up, but {self.model} is an Ollama cloud model: conversations go to "
                          "Ollama's servers")
        if self.vision_model and not self._pulled(self.vision_model, names):
            return WARN, f"up, {self.model} available, vision model {self.vision_model} isn't pulled"
        if self.heavy_model and not self._pulled(self.heavy_model, names):
            return WARN, (f"up, {self.model} available; heavy model {self.heavy_model} is not pulled, "
                          f"so \"think hard\" uses {self.model} (run: ollama pull {self.heavy_model})")
        heavy = f", heavy {self.heavy_model}" if self.heavy_model else ""
        return OK, f"up, {self.model} available{heavy}"


class DatabaseCheck(HealthCheck):
    """Nandi's SQLite DB passes an integrity check and accepts writes.

    On failure the detail names the newest known-good snapshot and the command
    that restores it (restoring data is your call: it discards newer data).
    """

    name = "database"

    def __init__(self, db_path: str | Path, snapshots=None):
        self.path = Path(db_path)
        self.snapshots = snapshots

    def run(self) -> tuple[str, str]:
        status, detail = self._probe()
        if status == FAIL and self.snapshots is not None:
            try:
                good = self.snapshots.latest_good()
            except Exception:  # noqa: BLE001 - the hint is optional
                good = None
            if good is not None:
                detail += (f"; last known-good snapshot {good.id} ({good.when}): "
                           f"python -m nandi snapshot restore {good.id} --only data")
        return status, detail

    def _probe(self) -> tuple[str, str]:
        if not self.path.exists():
            return OK, "not created yet"
        try:
            conn = sqlite3.connect(str(self.path), timeout=5)
        except sqlite3.Error as exc:
            return FAIL, f"cannot open {self.path.name}: {exc}"
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()[0]
            if result != "ok":
                return FAIL, f"integrity check failed: {result}"
            conn.execute("BEGIN IMMEDIATE")  # takes the write lock: proves the DB is writable
            conn.rollback()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower():
                return WARN, "busy (locked by another writer)"
            return FAIL, str(exc)
        except sqlite3.DatabaseError as exc:
            return FAIL, f"database error: {exc}"
        finally:
            conn.close()
        return OK, "integrity ok, writable"


class McpCheck(HealthCheck):
    """Configured MCP servers are connected and answering. Warns rather than fails:
    Nandi works without them, it just has fewer tools."""

    name = "mcp"

    def __init__(self, configured: list[str], problems: list[str] | None = None,
                 manager_getter: Callable[[], object] | None = None):
        self.configured = configured
        self.problems = problems or []
        if manager_getter is None:
            from ..mcp_client import get_manager as manager_getter
        self.manager_getter = manager_getter

    def run(self) -> tuple[str, str]:
        if self.problems:
            return WARN, "config problems: " + "; ".join(self.problems)
        manager = self.manager_getter()
        if manager is None:
            return OK, (f"{len(self.configured)} server(s) configured ({', '.join(self.configured)}); "
                        "checked inside a running Nandi (nandi mcp lists their tools)")
        down = {n: s for n, s in manager.status().items() if s != "connected" or not manager.ping(n)}
        if down:
            return WARN, "; ".join(f"{n}: {s if s != 'connected' else 'not answering'}"
                                   for n, s in down.items())
        return OK, f"{len(manager.status())} connected: {', '.join(manager.status())}"


class VoiceAssetsCheck(HealthCheck):
    name = "voice_assets"

    def __init__(self, config):
        self.config = config

    def run(self) -> tuple[str, str]:
        from ..voice.factory import pipecat_readiness
        details, issues = pipecat_readiness(self.config)
        return (WARN if issues else OK), "; ".join(issues + details)


class ConfigCheck(HealthCheck):
    """Every config/*.toml parses, so the next start won't fail on a bad edit."""

    name = "config"

    def __init__(self, config_dir: str | Path):
        self.dir = Path(config_dir)

    def run(self) -> tuple[str, str]:
        files = sorted(self.dir.glob("*.toml")) if self.dir.is_dir() else []
        broken = []
        for f in files:
            try:
                with f.open("rb") as fh:
                    tomllib.load(fh)
            except (tomllib.TOMLDecodeError, OSError, UnicodeDecodeError) as exc:
                broken.append(f"{f.name}: {exc}")
        if broken:
            return FAIL, "Nandi will not start with this config: " + "; ".join(broken)
        return OK, f"{len(files)} files parse"


class DiskCheck(HealthCheck):
    """Free space where Nandi keeps its data."""

    name = "disk"

    def __init__(self, path: str | Path, warn_gb: float = 2.0, fail_gb: float = 0.5):
        self.path = Path(path)
        self.warn_gb = warn_gb
        self.fail_gb = fail_gb

    def run(self) -> tuple[str, str]:
        path = self.path
        while not path.exists() and path.parent != path:
            path = path.parent
        free_gb = shutil.disk_usage(path).free / 1e9
        detail = f"{free_gb:.1f} GB free"
        if free_gb < self.fail_gb:
            return FAIL, detail
        if free_gb < self.warn_gb:
            return WARN, detail
        return OK, detail


class TurnErrorsCheck(HealthCheck):
    """Share of turns that failed recently (from the traces)."""

    name = "turn_errors"

    def __init__(self, store, window_secs: float = 900, warn_rate: float = 0.2,
                 fail_rate: float = 0.5, min_samples: int = 5):
        self.store = store
        self.window = window_secs
        self.warn_rate = warn_rate
        self.fail_rate = fail_rate
        self.min_samples = min_samples

    def run(self) -> tuple[str, str]:
        stats = {s.name: s for s in self.store.operation_stats(self.window, prefix="nandi.turn")}
        turn = stats.get("nandi.turn")
        mins = round(self.window / 60)
        if turn is None or turn.count < self.min_samples:
            return OK, f"{turn.count if turn else 0} turns in the last {mins} min (too few to judge)"
        detail = f"{turn.errors}/{turn.count} turns failed in the last {mins} min"
        if turn.error_rate >= self.fail_rate:
            return FAIL, detail
        if turn.error_rate >= self.warn_rate:
            return WARN, detail
        return OK, detail


class LatencyCheck(HealthCheck):
    """p95 time to Nandi's first word (from the traces)."""

    name = "latency"

    def __init__(self, store, window_secs: float = 900, warn_ms: float = 5000, min_samples: int = 5):
        self.store = store
        self.window = window_secs
        self.warn_ms = warn_ms
        self.min_samples = min_samples

    def run(self) -> tuple[str, str]:
        vals = self.store.attribute_values("nandi.turn", "nandi.first_chunk_ms", self.window)
        if len(vals) < self.min_samples:
            return OK, f"{len(vals)} timed turns (too few to judge)"
        p95 = self.store.percentile(vals, 0.95)
        p50 = self.store.percentile(vals, 0.50)
        detail = f"first word p50 {p50:.0f} ms, p95 {p95:.0f} ms"
        return (WARN if p95 > self.warn_ms else OK), detail


class ComponentsCheck(HealthCheck):
    """Background components the watchdog supervises."""

    name = "components"

    def __init__(self, watchdog):
        self.watchdog = watchdog

    def run(self) -> tuple[str, str]:
        status = self.watchdog.status()
        if not status:
            return OK, "none supervised"
        given_up = [n for n, s in status.items() if s == "gave_up"]
        down = [n for n, s in status.items() if s == "down"]
        detail = ", ".join(f"{n}: {s}" for n, s in sorted(status.items()))
        if given_up:
            return FAIL, detail
        if down:
            return WARN, detail
        return OK, detail


def build_checks(config, store=None, watchdog=None, snapshots=None) -> list[HealthCheck]:
    """The standard set of checks for this configuration."""
    checks: list[HealthCheck] = []
    h = lambda key, default: config.get("health", key, default=default)  # noqa: E731
    if str(config.get("models", "default", default="ollama")).lower() == "ollama":
        o = config.get("models", "ollama", default={}) or {}
        hv = config.get("models", "heavy", default={}) or {}
        heavy = (hv.get("model") or o.get("heavy_model")) if hv.get("enabled", True) else None
        vision = config.get("vision", default={}) or {}
        checks.append(OllamaCheck(o.get("host", "http://localhost:11434"),
                                  o.get("model", "qwen2.5:7b-instruct"), heavy_model=heavy or None,
                                  vision_model=vision.get("model") if vision.get("enabled", True) else None))
    if config.get("voice", "stt", "engine", default=None):
        checks.append(VoiceAssetsCheck(config))
    db_path = config.resolve_path(config.get("memory", "db_path", default="data/nandi.db"))
    checks.append(ConfigCheck(config.root / "config"))
    try:
        from ..mcp_client.config import servers_from_config
        servers, problems = servers_from_config(config)
    except Exception as exc:  # noqa: BLE001 - e.g. a permissions.toml that doesn't parse
        servers, problems = [], [str(exc)]
    if servers or problems:
        checks.append(McpCheck([s.name for s in servers], problems))
    checks.append(DatabaseCheck(db_path, snapshots=snapshots))
    checks.append(DiskCheck(Path(db_path).parent, warn_gb=float(h("disk_warn_gb", 2.0)),
                            fail_gb=float(h("disk_fail_gb", 0.5))))
    if store is not None:
        window = float(h("window_mins", 15)) * 60
        min_samples = int(h("min_samples", 5))
        checks.append(TurnErrorsCheck(store, window, warn_rate=float(h("error_rate_warn", 0.2)),
                                      fail_rate=float(h("error_rate_fail", 0.5)),
                                      min_samples=min_samples))
        checks.append(LatencyCheck(store, window, warn_ms=float(h("latency_warn_ms", 5000)),
                                   min_samples=min_samples))
    if watchdog is not None:
        checks.append(ComponentsCheck(watchdog))
    return checks
