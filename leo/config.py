"""Configuration loading for Leo.

Resolves the project root (``LEO_HOME`` env var, else the repo root), loads
``config/leo.toml`` (writing defaults if absent), applies an optional
``config/leo.local.toml`` override, and exposes a simple attribute-style view.
Uses only the standard library (``tomllib``, available in Python 3.11+).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

# Defaults are mirrored in config/leo.toml; kept here so Leo runs even if that
# file is deleted. Keep the two in sync when you change defaults.
_DEFAULT_LEO_TOML = """\
[app]
name = "Leo"
wake_word = "hey leo"
default_session = "default"
persona = "You are Leo, a concise, helpful, voice-first personal assistant. Keep replies short and natural unless asked for detail."

[models]
default = "ollama"
fallback = "mock"

[models.ollama]
host = "http://localhost:11434"
model = "qwen2.5:7b-instruct"
temperature = 0.7
keep_alive = "30m"
num_predict = 220

[models.heavy]
enabled = true
model = "qwen3-coder:30b"
keep_alive = "2m"
num_ctx = 8192
num_predict = 1500

[agent]
enabled = true
max_steps = 4
temperature = 0.3
num_predict = 1500

[models.cloud]
enabled = false
provider = "none"
model = ""

[memory]
db_path = "data/leo.db"
context_turns = 6

[memory.ltm]
enabled = true
embedder = "auto"
fastembed_model = "BAAI/bge-small-en-v1.5"
embed_model = "nomic-embed-text"
top_k = 4
min_score = 0

[logging]
level = "INFO"
console_level = "WARNING"
dir = "logs"

[voice]
engine = "auto"
sample_rate = 16000
wake_word = "hey_jarvis"
wake_threshold = 0.35
half_duplex = true
half_duplex_tail_secs = 0.5
vad_stop_secs = 0.6
wake_phrases = ["hey leo", "hi leo", "ok leo", "okay leo", "hello leo", "leo"]
wake_timeout_secs = 30

[voice.record]
silence_ms = 1500
max_ms = 15000
rms_threshold = 500

[voice.stt]
model = "base.en"
hotwords = "Leo"
compute_type = "int8"
language = "en"

[voice.tts]
voice_path = ""

[tools]
confirm_timeout_secs = 60
command_timeout_secs = 30
command_cwd = ""

[coding]
model = "ollama_chat/qwen3-coder:30b"
aider_cmd = "aider"
timeout_secs = 1800
worktree_dir = "~/.leo/worktrees"

[calendar]
ics_path = ""

[reminders]
poll_seconds = 15

[observability]
enabled = true
db_path = "data/telemetry.db"
retention_days = 7

[health]
enabled = true
interval_secs = 300
cron = []
notify = true
window_mins = 15
min_samples = 5
error_rate_warn = 0.2
error_rate_fail = 0.5
latency_warn_ms = 5000
disk_warn_gb = 2.0
disk_fail_gb = 0.5

[watchdog]
enabled = true
interval_secs = 30
restart_ollama = true
max_restarts = 5
restart_window_mins = 10

[snapshots]
enabled = true
dir = "data/snapshots"
keep = 10
min_interval_hours = 24
auto_rollback_config = true

[diagnosis]
enabled = true
use_model = true
model = "heavy"
num_ctx = 8192
max_evidence_chars = 8000
window_mins = 60
min_interval_mins = 30

[mcp]
enabled = true
startup_timeout_secs = 60
call_timeout_secs = 60
max_result_chars = 4000
"""


def project_root() -> Path:
    """Return Leo's home directory (``LEO_HOME`` or the repo root)."""
    env = os.environ.get("LEO_HOME")
    if env:
        return Path(env).expanduser().resolve()
    # leo/config.py -> leo/ -> <repo root>
    return Path(__file__).resolve().parents[1]


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


class Config:
    """Read-only, attribute/dict-accessible view over the loaded TOML."""

    def __init__(self, data: dict[str, Any], root: Path):
        self._data = data
        self.root = root

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, *keys: str, default: Any = None) -> Any:
        """Nested lookup: ``config.get("models", "ollama", "model")``."""
        node: Any = self._data
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    def resolve_path(self, relative: str) -> Path:
        """Resolve a config path (e.g. data/leo.db) against the project root."""
        p = Path(relative)
        return p if p.is_absolute() else (self.root / p)

    @property
    def data(self) -> dict[str, Any]:
        return self._data


def load_config() -> Config:
    """Load configuration, creating defaults on first run."""
    root = project_root()
    config_dir = root / "config"
    config_dir.mkdir(parents=True, exist_ok=True)

    leo_toml = config_dir / "leo.toml"
    if not leo_toml.exists():
        leo_toml.write_text(_DEFAULT_LEO_TOML, encoding="utf-8")

    with leo_toml.open("rb") as fh:
        data = tomllib.load(fh)

    local = config_dir / "leo.local.toml"
    if local.exists():
        with local.open("rb") as fh:
            data = _deep_merge(data, tomllib.load(fh))

    # Ensure runtime directories exist.
    (root / data.get("logging", {}).get("dir", "logs")).mkdir(parents=True, exist_ok=True)
    db_rel = data.get("memory", {}).get("db_path", "data/leo.db")
    (root / Path(db_rel).parent).mkdir(parents=True, exist_ok=True)

    return Config(data, root)
