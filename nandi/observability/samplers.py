"""What Nandi can do and what it is using, for the dashboard (Phase 7).

* ``publish_capabilities``: the tools on offer (built-in and MCP), written to the
  ``capabilities`` table at start and again whenever the set changes (an MCP server
  connecting later adds its tools).
* ``ResourceSampler``: every ``[dashboard] resource_secs`` (30 s) in the process that owns the
  shared background jobs, the CPU and memory of every live Nandi process (psutil), GPU memory
  and use (NVML, when ``nvidia-ml-py`` is installed) and the models Ollama has loaded
  (``/api/ps``). Samples go through the non-blocking event queue.

Each probe that can't run (psutil missing, no NVIDIA GPU, Ollama down) is skipped, so the
dashboard shows "not measured" rather than a made-up zero.
"""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

from ..logging_setup import get_logger
from .events import record_resource

log = get_logger("nandi.observability.samplers")


def _unavailable(tool, probe: bool) -> str | None:
    if tool.name == "calendar_read":
        if not tool.ics_path:
            return "Set calendar.ics_path to a local calendar file."
        if not Path(tool.ics_path).expanduser().is_file():
            return "Calendar file missing."
    if tool.name == "web" and not tool.settings.enabled:
        return "Search and news are disabled in web.enabled."
    if tool.name == "app_usage" and (not tool.enabled or tool.store is None):
        return "App usage tracking is disabled."
    if tool.name == "screen_read":
        if tool.backend is None or tool.validate({}) is not None:
            return "A local vision model is required."
        if probe and not tool.backend.has_model(tool.settings.model):
            return f"Vision model {tool.settings.model} is missing or Ollama is unavailable."
    return None


def capability_rows(registry, *, probe: bool = False) -> list[dict]:
    rows = []
    for tool in registry.tools:
        try:
            functions = [s["function"]["name"] for s in tool.functions()]
        except Exception:  # noqa: BLE001 - a broken tool still shows up, with no functions
            functions = []
        server = getattr(getattr(tool, "server", None), "name", None)
        confirm = getattr(tool, "confirm_action", None)
        if server and getattr(tool, "confirm", False):
            confirm = "confirm"
        reason = _unavailable(tool, probe)
        rows.append({"name": tool.name, "description": getattr(tool, "description", "") or "",
                     "functions": functions, "confirm": confirm,
                     "source": f"mcp:{server}" if server else "built-in",
                     "enabled": reason is None, "reason": reason})
    for server, state in registry.provider_status().items():
        if state != "connected":
            rows.append({"name": f"mcp:{server}", "description": "MCP server", "functions": [],
                         "confirm": None, "source": f"mcp:{server}", "enabled": False,
                         "reason": "Server disconnected. Check its configuration and startup log."})
    return rows


_published: tuple[str, ...] | None = None
_registry = None


def watch_registry(registry) -> None:
    """The registry the resource sampler re-checks for new tools (set by ``build_orchestrator``)."""
    global _registry
    _registry = registry


def publish_capabilities(store, registry, force: bool = False, *, probe: bool = False) -> bool:
    """Write the tool list when it changed since the last call (or ``force``). Never raises."""
    global _published
    if store is None or registry is None:
        return False
    try:
        rows = capability_rows(registry, probe=probe)
        names = tuple(sorted(json.dumps(r, sort_keys=True) for r in rows))
        if not force and names == _published:
            return False
        store.replace_capabilities(rows)
        _published = names
        return True
    except Exception:  # noqa: BLE001 - monitoring must never break Nandi
        log.warning("could not record the capability list", exc_info=True)
        return False


class ResourceSampler:
    def __init__(self, store, ollama_host: str | None = None, registry=None):
        self.store = store
        self.ollama_host = (ollama_host or "").rstrip("/")
        self._host_checked = False
        self.registry = registry
        self._nvml = None
        self._nvml_tried = False
        self._procs: dict[int, object] = {}   # kept between samples: cpu_percent measures since the last call

    def sample(self) -> None:
        """One round of samples. Never raises."""
        for probe in (self._processes, self._gpu, self._ollama):
            try:
                probe()
            except Exception:  # noqa: BLE001
                log.debug("resource probe %s failed", probe.__name__, exc_info=True)
        registry = self.registry if self.registry is not None else _registry
        if registry is not None:
            publish_capabilities(self.store, registry, probe=True)

    def _processes(self) -> None:
        try:
            import psutil
        except ImportError:
            return
        rows = self.store.live_processes()
        now = time.time()
        # Ignore stale rows whose heartbeats expired (> 5 min): avoids probing recycled Windows PIDs.
        fresh = [r for r in rows if now - float(r["heartbeat_ts"] or 0) <= 300]
        live = {int(r["pid"]) for r in fresh}
        for pid in list(self._procs):
            if pid not in live:
                del self._procs[pid]
        for row in fresh:
            pid = int(row["pid"])
            try:
                proc = self._procs.get(pid)
                if proc is None:
                    cand = psutil.Process(pid)
                    # Verify this PID is actually a Python/Nandi process, not a recycled unrelated PID.
                    name = (cand.name() or "").lower()
                    if "python" not in name and "nandi" not in name:
                        continue
                    proc = self._procs[pid] = cand
                with proc.oneshot():
                    cpu = proc.cpu_percent(interval=None)   # since the previous sample
                    rss = proc.memory_info().rss
                    threads = proc.num_threads()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                self._procs.pop(pid, None)
                continue
            details = {"pid": row["pid"], "service": row["service"], "threads": threads,
                       "process_row": row["id"]}
            record_resource("cpu_percent", row["service"], cpu, details)
            record_resource("rss_mb", row["service"], round(rss / 2**20, 1), details)
        record_resource("system_cpu_percent", "system", psutil.cpu_percent(interval=None))
        vm = psutil.virtual_memory()
        record_resource("system_ram_percent", "system", vm.percent,
                        {"total_mb": round(vm.total / 2**20), "used_mb": round(vm.used / 2**20)})

    def _gpu(self) -> None:
        if not self._nvml_tried:
            self._nvml_tried = True
            try:
                import pynvml
                pynvml.nvmlInit()
                self._nvml = pynvml
            except Exception:  # noqa: BLE001 - not installed, or no NVIDIA GPU
                self._nvml = None
        if self._nvml is None:
            return
        nv = self._nvml
        for i in range(nv.nvmlDeviceGetCount()):
            h = nv.nvmlDeviceGetHandleByIndex(i)
            mem = nv.nvmlDeviceGetMemoryInfo(h)
            util = nv.nvmlDeviceGetUtilizationRates(h)
            name = nv.nvmlDeviceGetName(h)
            name = name.decode() if isinstance(name, bytes) else str(name)
            details = {"index": i, "total_mb": round(mem.total / 2**20), "used_mb": round(mem.used / 2**20)}
            record_resource("gpu_mem_percent", name, round(100 * mem.used / mem.total, 1), details)
            record_resource("gpu_util_percent", name, float(util.gpu), details)

    def _ollama(self) -> None:
        if not self.ollama_host:
            return
        if not self._host_checked:   # Windows: localhost tries IPv6 first, and Ollama is IPv4 only
            from urllib.parse import urlsplit
            from ..models.hosts import prefer_ipv4_loopback
            resolved = prefer_ipv4_loopback(self.ollama_host).rstrip("/")
            if resolved != self.ollama_host.rstrip("/") or (urlsplit(resolved).hostname or "").lower() != "localhost":
                self.ollama_host = resolved
                self._host_checked = True
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f"{self.ollama_host}/api/ps", timeout=2) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except (OSError, ValueError):
            return      # Ollama down: the health checks and fast probe report that
        models = data.get("models") or []
        record_resource("ollama_loaded", "ollama", float(len(models)))
        for m in models:
            size, vram = m.get("size") or 0, m.get("size_vram") or 0
            record_resource("ollama_model_vram_mb", m.get("name") or m.get("model") or "?",
                            round(vram / 2**20, 1),
                            {"size_mb": round(size / 2**20, 1), "on_gpu_percent":
                             round(100 * vram / size, 1) if size else None,
                             "expires_at": m.get("expires_at")})
