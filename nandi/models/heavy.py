"""The heavy model: a bigger local model for the turns where you ask Nandi to take its time.

Nandi's resident model (``[models.ollama] model``, a 7B) fits the 6 GB GPU and keeps
voice snappy. The heavy model (``[models.heavy] model``, e.g. ``qwen3-coder:30b``)
gives better answers but mostly runs from system RAM. Measured on the target
laptop (RTX 3060 6 GB, 32 GB RAM): about 28 s to load, prompts read about 5x
slower, then about two-thirds of the 7B's writing speed. So it is used only on
request ("think hard about ...", "take your time and ...", "use the big model to ...")
and for background work such as failure diagnosis, never for ordinary turns.

It runs on the same Ollama server, so nothing leaves the machine. Loading it
pushes the resident model out of the GPU; once the heavy model's short
``keep_alive`` expires, ``schedule_rewarm`` loads the resident model again so
the next ordinary turn isn't slow.
"""

from __future__ import annotations

import re
import threading
from typing import Callable

from ..logging_setup import get_logger

log = get_logger("nandi.models.heavy")

_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")


def parse_keep_alive(value) -> float | None:
    """Seconds for an Ollama keep_alive ("2m", "1h30m", "90s", 300). None = forever (negative)."""
    if isinstance(value, bool):
        raise ValueError(f"bad keep_alive {value!r}")
    if isinstance(value, (int, float)):
        return None if value < 0 else float(value)
    text = str(value).strip().lower()
    if not text:
        return 300.0  # Ollama's default
    try:
        number = float(text)
        return None if number < 0 else number
    except ValueError:
        pass
    if text.startswith("-"):
        return None
    total, pos = 0.0, 0
    for m in _DURATION.finditer(text):
        if m.start() != pos:
            raise ValueError(f"bad keep_alive {value!r}")
        n, unit = float(m.group(1)), m.group(2)
        total += n * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[unit]
        pos = m.end()
    if pos != len(text):
        raise ValueError(f"bad keep_alive {value!r}")
    return total


def resolve_model_choice(config, choice) -> tuple[str, str | None]:
    """A background job's ``model`` setting -> (Ollama model, keep_alive).

    "heavy" is the [models.heavy] model with its keep_alive when that path is on, else the
    resident model; "" is the resident model; anything else is that model's name. An empty
    model name means "the backend's own model"; a keep_alive means re-warm the resident
    model afterwards.
    """
    choice = str(choice or "").strip()
    if choice.lower() != "heavy":
        return choice, None
    h = config.get("models", "heavy", default={}) or {}
    if h.get("enabled", True) and h.get("model"):
        return str(h["model"]), h.get("keep_alive", "2m")
    return "", None


class HeavyModel:
    def __init__(self, backend, model: str, keep_alive: str = "2m", num_ctx: int = 8192,
                 num_predict: int = 1500, timer_factory: Callable = threading.Timer):
        self.backend = backend
        self.model = model
        self.keep_alive = keep_alive
        self.num_ctx = int(num_ctx)
        self.num_predict = int(num_predict)
        self._timer_factory = timer_factory
        self._timer = None
        self._lock = threading.Lock()

    @classmethod
    def from_config(cls, config, backend) -> "HeavyModel | None":
        """The configured heavy model, or None when it's off or the backend can't serve it."""
        h = config.get("models", "heavy", default={}) or {}
        if not h.get("enabled", True):
            return None
        model = h.get("model") or config.get("models", "ollama", "heavy_model", default="")
        if not model or not hasattr(backend, "has_model"):
            return None  # only a local Ollama backend can switch models per request
        from .ollama_backend import is_cloud_model

        if is_cloud_model(model):
            log.warning("[models.heavy] model %s is an Ollama cloud model (it runs on Ollama's "
                        "servers); the heavy model must be local, so it's off", model)
            return None
        return cls(backend, str(model), keep_alive=h.get("keep_alive", "2m"),
                   num_ctx=int(h.get("num_ctx", 8192)), num_predict=int(h.get("num_predict", 1500)))

    def available(self) -> bool:
        """True when the heavy model is pulled on the Ollama server."""
        return bool(self.backend.has_model(self.model))

    def loaded(self) -> bool:
        """True when it's already in memory (no load wait)."""
        loaded = getattr(self.backend, "loaded_models", None)
        return bool(loaded and self.model in loaded())

    def opts(self) -> dict:
        """Per-request options that make the backend use the heavy model."""
        opts = {"model": self.model, "keep_alive": self.keep_alive, "num_predict": self.num_predict}
        if self.num_ctx:
            opts["num_ctx"] = self.num_ctx
        return opts

    def cancel_rewarm(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def schedule_rewarm(self, rewarm: Callable[[], object]) -> None:
        """Reload the resident model once the heavy model has been unloaded."""
        try:
            secs = parse_keep_alive(self.keep_alive)
        except ValueError:
            log.warning("bad [models.heavy] keep_alive %r; not re-warming", self.keep_alive)
            return
        if secs is None:
            return  # heavy model stays loaded: re-warming would just evict it

        def run() -> None:
            with self._lock:
                if self._timer is not timer:  # a cancelled timer may already be waking
                    return
                self._timer = None
            try:
                rewarm()
                log.info("resident model re-warmed after the heavy model")
            except Exception:  # noqa: BLE001 - best-effort
                log.exception("re-warming the resident model failed")

        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = timer = self._timer_factory(secs + 3, run)
            self._timer.daemon = True
            self._timer.start()
