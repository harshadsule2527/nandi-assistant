"""Configuration loading for Nandi.

Resolves the project root (``NANDI_HOME`` env var, else the repo root), loads
``config/nandi.toml`` (writing defaults if absent), applies an optional
``config/nandi.local.toml`` override, then the file named by ``NANDI_CONFIG_EXTRA`` if
set (self-improvement trials use it to try a setting without touching your files),
and exposes a simple attribute-style view.
Uses only the standard library (``tomllib``, available in Python 3.11+).
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any

# Defaults are mirrored in config/nandi.toml; kept here so Nandi runs even if that
# file is deleted. Keep the two in sync when you change defaults.
_DEFAULT_NANDI_TOML = """\
[privacy]
local_only = true

[app]
name = "Nandi"
wake_word = "hey nandi"
default_session = "default"
persona = "You are Nandi, a concise, helpful, voice-first personal assistant. Keep replies short and natural unless asked for detail."

[personality]
tone = "warm"
length = "short"
language = "auto"
suggestions = "contextual"

[routing]
enabled = true
reuse_warm_small = true

[models]
default = "ollama"
fallback = "mock"

[models.ollama]
hinglish_chat = true
prefer_resident_voice = true
host = "http://localhost:11434"
model = "qwen2.5:7b-instruct"
temperature = 0.7
keep_alive = "30m"
num_predict = 220
num_ctx = 8192
num_gpu = 99
start_if_down = true
start_wait_secs = 60
retry_secs = 10

[models.heavy]
enabled = true
model = "qwen3-coder:30b"
keep_alive = "2m"
num_ctx = 8192
num_predict = 1500

[vision]
enabled = true
model = "qwen3-vl:4b-instruct"
keep_alive = "1m"
saved_keep_alive = "5m"
num_ctx = 4096
num_predict = 300
temperature = 0.2
max_side = 1920
num_gpu = 99
timeout_secs = 180

[usage]
enabled = true
interval_secs = 5
idle_mins = 2
count_media_when_idle = true
keep_days = 90
ignore = []

[brief]
sections = ["focus", "calendar", "reminders", "usage", "news"]
news_items = 3
at = ""
check_in_at = ""
smart_start_hour = 9
smart_end_hour = 19

[focus]
idle_pause_minutes = 0

[agent]
enabled = true
max_steps = 4
temperature = 0.3
num_predict = 1500

[memory]
db_path = "data/nandi.db"
context_turns = 6

[memory.ltm]
enabled = true
embedder = "auto"
fastembed_model = "BAAI/bge-small-en-v1.5"
embed_model = "nomic-embed-text"
top_k = 4
min_score = 0

[documents]
semantic_search = true

[logging]
level = "INFO"
console_level = "WARNING"
dir = "logs"

[voice]
engine = "auto"
sample_rate = 16000
wake_word = "hey_jarvis"
wake_threshold = 0.35
echo_cancellation = "auto"
echo_delay_ms = 0
noise_suppression = true
auto_gain_control = true
half_duplex = true
half_duplex_tail_secs = 0.5
mic_recovery = true
mic_stall_secs = 3
control = true
vad_start_secs = 0.1
vad_stop_secs = 0.4
vad_min_volume = 0.25
interrupt_min_words = 2
interrupt_phrases = ["stop", "wait", "nandi", "nandy", "cancel", "enough", "quiet", "ruko", "bas", "chup"]
wake_phrases = ["hey nandi", "hi nandi", "ok nandi", "okay nandi", "hello nandi", "nandi",
                "hey nandy", "hi nandy", "ok nandy", "okay nandy", "hello nandy", "nandy"]
wake_timeout_secs = 30
voice_wake = "auto"
voice_wake_threshold = 0.68
voice_follow_ups = "yours"
guests_can_wake = false
voice_profile = "data/voice_profile.json"
call_phrases = ["are you there", "you there", "listen", "hello", "wake up", "suno", "suniye", "kidhar ho", "kahan ho", "uth jao", "utho"]
sleep_phrases = ["go to sleep", "stop listening", "sleep", "so jao"]

[voice.record]
silence_ms = 1500
max_ms = 15000
rms_threshold = 500

[voice.stt]
engine = "sherpa-offline"
model = "models/asr/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
threads = 4
hotwords = "Nandi, Hey Nandi, Hi Nandi, Okay Nandi, Hello Nandi"
hotwords_apps = true
hotwords_score = 1.5
blank_penalty = 1.0
language_guard = true
wake_retry = true
hinglish = true
hinglish_model = "models/whisper/hinglish-swift"
hinglish_ctc = "models/asr/indicconformer-hi"
hinglish_verifier = "models/asr/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11"
compute_type = "int8"
language = "en"
tail_secs = 0.6

[voice.tts]
engine = "pocket"
voice = ""
speed = 1.0
voice_path = ""

[tools]
confirm_timeout_secs = 60
command_timeout_secs = 30
command_cwd = ""
system_step_percent = 10

[coding]
model = "ollama_chat/qwen3-coder:30b"
aider_cmd = "aider"
timeout_secs = 1800
worktree_dir = "~/.nandi/worktrees"

[calendar]
ics_path = ""

[reminders]
poll_seconds = 15

[observability]
enabled = true
db_path = "data/telemetry.db"
retention_days = 30

[dashboard]
enabled = true
port = 8766
heartbeat_secs = 10
resource_secs = 30
log_level = "INFO"
info_log_days = 7
keep_request_text = true
queue_size = 5000
service_url = "http://127.0.0.1:8765"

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
review_when_idle = true
idle_mins = 10
idle_gap_mins = 60

[mcp]
enabled = true
startup_timeout_secs = 60
call_timeout_secs = 60
max_result_chars = 4000

[web]
enabled = false
search_results = 5
region = "us-en"
safesearch = "moderate"
news_edition = ""
news_items = 5
timeout_secs = 15
max_page_kb = 3000
max_page_chars = 4000
browser = "default"
profile = ""
github_repo = ""

[research]
enabled = false
daily_at = "10:00"
idle_mins = 10
packages = "auto"
feeds = ["https://github.com/ollama/ollama/releases.atom", "https://github.com/Aider-AI/aider/releases.atom"]
allowed_hosts = ["pypi.org", "github.com"]
model = "heavy"
max_items_per_run = 10
include_prereleases = false
feed_days = 30
timeout_secs = 20
notify = true
db_path = "data/research.db"

[improve]
enabled = false
level = 1
daily_at = "11:00"
idle_mins = 15
mistake_gap_mins = 60
max_trials_per_run = 1
min_release_age_days = 7
probation_hours = 24
probation_min_turns = 10
baseline_days = 3
restart_when_idle = true
discover_local_models = true
max_model_gb = 6.0
tunable = ["models.ollama.model", "voice.stt.model", "voice.stt.compute_type", "memory.ltm.fastembed_model", "memory.ltm.top_k", "app.persona"]
trial_dir = "~/.nandi/trials"
keep_trials = 5
bench_timeout_secs = 2400
test_timeout_secs = 1800
uv = "uv"
notify = true
db_path = "data/improve.db"

[improve.explore]

[stt]
train_dir = "data/stt/train"
keep_turns = false
keep_turns_owner_only = false
conversations_dir = "data/stt/conversations"
wake_dir = "data/stt/wake"
runs_dir = "data/stt/runs"
models_dir = "models/asr"
wsl_distro = "Ubuntu-24.04"
wsl_python = "~/leo-stt/.venv/bin/python"
wsl_work = "~/leo-stt/runs"
epochs = 8
batch = 4
lr = 0.0005
adapter_dim = 32
min_free_gb = 4.5

[bench]
dir = "data/bench"
own_cases = "data/evals/own_cases.jsonl"
"""


EXTRA_CONFIG_ENV = "NANDI_CONFIG_EXTRA"


def project_root() -> Path:
    """Return Nandi's home directory (``NANDI_HOME`` or the repo root)."""
    env = os.environ.get("NANDI_HOME")
    if env:
        return Path(env).expanduser().resolve()
    # nandi/config.py -> nandi/ -> <repo root>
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
        """Resolve a config path (e.g. data/nandi.db) against the project root."""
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

    nandi_toml = config_dir / "nandi.toml"
    if not nandi_toml.exists():
        nandi_toml.write_text(_DEFAULT_NANDI_TOML, encoding="utf-8")

    with nandi_toml.open("rb") as fh:
        data = tomllib.load(fh)

    local = config_dir / "nandi.local.toml"
    if local.exists():
        with local.open("rb") as fh:
            data = _deep_merge(data, tomllib.load(fh))

    extra = os.environ.get(EXTRA_CONFIG_ENV)
    if extra:
        with Path(extra).open("rb") as fh:
            overlay = tomllib.load(fh)
        # A benchmark or trial must not be able to opt out on the user's behalf.
        overlay.pop("privacy", None)
        data = _deep_merge(data, overlay)

    from .privacy import apply_policy
    apply_policy(data)

    # Ensure runtime directories exist.
    (root / data.get("logging", {}).get("dir", "logs")).mkdir(parents=True, exist_ok=True)
    db_rel = data.get("memory", {}).get("db_path", "data/nandi.db")
    (root / Path(db_rel).parent).mkdir(parents=True, exist_ok=True)

    return Config(data, root)
