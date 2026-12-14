"""Where improvement candidates come from, and which ones only you may adopt.

* **research**: package updates the research agent found (Phase 4 proposals).
* **discovery**: chat models already pulled in Ollama that fit the GPU and can call tools.
  Nothing is downloaded: to have Nandi try a model, pull it yourself.
* **explore**: settings values you listed under ``[improve.explore]``.
* **diagnosis** (level 2): code fixes the self-diagnosis proposed for failures Nandi had.

A candidate carries ``owner_reason`` when Nandi must not adopt it by itself, at any level:
a major version or a version outside pyproject's range, a setting not in
``[improve] tunable``, or code written from text fetched online.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from ..logging_setup import get_logger
from .store import Candidate

log = get_logger("nandi.improve.candidates")

DEFAULT_TUNABLE = ["models.ollama.model", "voice.stt.model", "voice.stt.compute_type",
                   "memory.ltm.fastembed_model", "memory.ltm.top_k", "app.persona"]


def tunable(config) -> set[str]:
    return {str(k) for k in config.get("improve", "tunable", default=DEFAULT_TUNABLE) or []}


def get_setting(config, key: str):
    return config.get(*key.split("."), default=None)


def setting_candidate(config, key: str, value, origin: str, title: str | None = None) -> Candidate:
    owner = None if key in tunable(config) else (
        f"{key} isn't in [improve] tunable, the settings Nandi may change by itself")
    return Candidate(key=f"setting:{key}={json.dumps(value, sort_keys=True)}", kind="setting",
                     origin=origin, title=title or f"set {key} = {value!r}",
                     spec={"key": key, "value": value, "from": get_setting(config, key)},
                     owner_reason=owner)


# -- packages (from the research agent) -------------------------------------------------


def major_bump(installed: str, latest: str) -> bool:
    """A change of major version (or of minor, below 1.0), where breaking changes are allowed."""
    from packaging.version import Version

    a, b = Version(installed), Version(latest)
    if a.major != b.major:
        return True
    return a.major == 0 and a.minor != b.minor


def package_candidate(name: str, installed: str, latest: str, requirement: str = "",
                      allowed: bool = True, ref: int | None = None) -> Candidate:
    owner = None
    if not allowed:
        owner = f"pyproject.toml asks for {requirement or name}, which rules out {latest}"
    elif major_bump(installed, latest):
        owner = f"a major version ({installed} -> {latest}) may break things the tests miss"
    return Candidate(key=f"package:{name}:{latest}", kind="package", origin="research",
                     title=f"upgrade {name} {installed} -> {latest}",
                     spec={"package": name, "from": installed, "to": latest,
                           "requirement": requirement, "research_proposal": ref},
                     owner_reason=owner)


def from_research(config) -> list[Candidate]:
    from packaging.version import InvalidVersion, Version

    from ..research.sources import installed_version
    from ..research.store import ResearchStore

    path = config.resolve_path(config.get("research", "db_path", default="data/research.db"))
    if not path.exists():
        return []
    store = ResearchStore(path)
    try:
        proposals = store.proposals(include_all=True, limit=500)
    finally:
        store.close()
    out = []
    for p in proposals:
        if p.kind != "package" or p.status == "dismissed":
            continue
        name, latest = p.data.get("package"), p.data.get("latest")
        if not name or not latest:
            continue
        have = installed_version(name)
        try:
            if have is None or Version(have) >= Version(latest):
                continue
        except InvalidVersion:
            continue
        out.append(package_candidate(name, have, latest, p.data.get("requirement", ""),
                                     bool(p.data.get("allowed_by_pyproject", True)), p.id))
    return out


# -- models already in Ollama --------------------------------------------------------------


def _post_json(url: str, payload: dict, timeout: float = 10) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def discover_models(config, backend=None) -> list[Candidate]:
    """Chat models pulled in Ollama that could replace the resident one: they call tools,
    run locally, and fit in ``[improve] max_model_gb``."""
    from ..models.ollama_backend import OllamaBackend, is_cloud_model

    o = config.get("models", "ollama", default={})
    backend = backend or OllamaBackend(host=o.get("host", "http://localhost:11434"),
                                       model=o.get("model", ""))
    if not backend.available():
        return []
    current = str(o.get("model", ""))
    heavy = str(config.get("models", "heavy", "model", default=""))
    limit = float(config.get("improve", "max_model_gb", default=6.0)) * 1e9
    try:
        models = backend._get_json("/api/tags").get("models", [])
    except Exception as exc:  # noqa: BLE001
        log.info("could not list Ollama models: %s", exc)
        return []
    out = []
    for m in models:
        name = m.get("name") or m.get("model") or ""
        if (not name or name in (current, heavy, f"{current}:latest") or is_cloud_model(name)
                or not m.get("size") or float(m["size"]) > limit):
            continue
        try:
            caps = _post_json(f"{backend.host}/api/show", {"model": name}).get("capabilities") or []
        except Exception as exc:  # noqa: BLE001
            log.info("could not inspect %s: %s", name, exc)
            continue
        if "tools" not in caps or "completion" not in caps:
            continue
        out.append(setting_candidate(config, "models.ollama.model", name, "discovery",
                                     f"use {name} as the everyday model (now {current})"))
    return out


# -- settings you listed to explore ----------------------------------------------------------


def from_explore(config) -> list[Candidate]:
    explore = config.get("improve", "explore", default={}) or {}
    out = []
    for key, values in explore.items():
        values = values if isinstance(values, list) else [values]
        current = get_setting(config, key)
        for v in values:
            if v != current:
                out.append(setting_candidate(config, str(key), v, "explore"))
    return out


# -- code fixes for Nandi's own failures (level 2) ---------------------------------------------


def from_diagnoses(telemetry) -> list[Candidate]:
    if telemetry is None:
        return []
    out = []
    for d in telemetry.diagnoses(limit=50):
        if not d.code_change or d.status != "open" or d.id is None:
            continue
        task = (f"Fix a failure Nandi's self-diagnosis found (diagnosis #{d.id}).\n\n"
                f"What happened: {d.summary}\nLikely cause: {d.cause}\n"
                f"Change to make: {d.code_change}\n\n"
                "Make the smallest change that fixes it, add a test for it, and keep all existing "
                "tests passing. Do not weaken permission checks, confirmations or the audit log, "
                "and do not add network access.")
        out.append(Candidate(key=f"code:diagnosis:{d.id}", kind="code", origin="diagnosis",
                             title=f"fix: {d.summary[:80]}",
                             spec={"task": task, "diagnosis": d.id}))
    return out


def gather(config, telemetry=None, level: int = 1) -> list[Candidate]:
    """Every candidate the sources offer now (the store drops ones it has seen)."""
    out: list[Candidate] = []
    sources = [("research", lambda: from_research(config)),
               ("explore", lambda: from_explore(config))]
    if config.get("improve", "discover_local_models", default=True):
        sources.append(("discovery", lambda: discover_models(config)))
    if level >= 2:
        sources.append(("diagnosis", lambda: from_diagnoses(telemetry)))
    for name, source in sources:
        try:
            out += source()
        except Exception:  # noqa: BLE001 - one source failing mustn't stop the others
            log.exception("candidate source %s failed", name)
    return out


def code_root() -> Path:
    return Path(__file__).resolve().parents[2]
