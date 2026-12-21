"""The local monitoring dashboard (Phase 7): ``python -m nandi dashboard``.

A separate, read-only process: FastAPI + uvicorn on ``127.0.0.1`` serving the built page
(``static/``, built from ``ui/`` with Vite) and an API over Nandi's local stores, with live
updates over Server-Sent Events. See ``server`` for access rules and ``data`` for the queries.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("nandi.dashboard")


def _state_path(config) -> Path:
    return config.resolve_path("data/run/dashboard.json")


def _running_instance(path: Path) -> dict | None:
    """The dashboard already running on this PC (its state file, if it still answers)."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{int(state['port'])}/api/window", timeout=1.5) as resp:
            if resp.headers.get("X-Nandi-Dashboard-Server") != "1":
                return None
            return state
    except urllib.error.HTTPError as exc:
        try:
            is_nandi = exc.headers.get("X-Nandi-Dashboard-Server") == "1"
            return state if exc.code == 401 and is_nandi else None
        finally:
            exc.close()
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write_state(path: Path, state: dict) -> None:
    import tempfile
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".dashboard-", suffix=".tmp", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state))
        try:
            os.chmod(tmp, 0o600)   # only this user may read the sign-in code (best effort on Windows)
        except OSError:
            pass
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def run_dashboard(config, port: int | None = None, open_browser: bool = True) -> int:
    try:
        import uvicorn

        from .server import create_app, new_code
    except ImportError as exc:
        print(f'The dashboard needs FastAPI, uvicorn and sse-starlette ({exc}). '
              'Install them with: pip install -e ".[dashboard]"')
        return 1
    from ..observability import store_path
    from . import data

    port = int(port or config.get("dashboard", "port", default=8766))
    state_file = _state_path(config)
    existing = _running_instance(state_file)
    if existing is not None:
        url = f"http://127.0.0.1:{existing['port']}/?code={existing['code']}"
        print(f"The dashboard is already running: {url}")
        if open_browser:
            webbrowser.open(url)
        return 0

    code = new_code()
    stores = data.Stores(store_path(config),
                         config.resolve_path(config.get("memory", "db_path", default="data/nandi.db")))
    from ..service.server import client_token
    from .service import ServiceClient
    service = ServiceClient(str(config.get("dashboard", "service_url", default="http://127.0.0.1:8765")),
                            lambda: client_token(config))
    from ..voice.control import run_file
    from .voice import VoiceLink
    voice_link = VoiceLink(run_file(config))
    app = create_app(stores, code, port=port,
                     interval_secs=float(config.get("health", "interval_secs", default=300)),
                     service=service, voice=voice_link)
    url = f"http://127.0.0.1:{port}/?code={code}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning",
                                           access_log=False, lifespan="off"))

    def announce():
        # Only once the socket is listening, so the browser never meets a refused connection.
        while not server.started and not server.should_exit:
            threading.Event().wait(0.05)
        if not server.started:
            return
        _write_state(state_file, {"port": port, "code": code, "pid": os.getpid()})
        print(f"Nandi dashboard: {url}\n(Ctrl+C stops it. It reads Nandi's data; it only sends what you type to Nandi's service, and the mic mute to voice.)", flush=True)
        if open_browser:
            webbrowser.open(url)

    threading.Thread(target=announce, name="dashboard-announce", daemon=True).start()
    log.info("dashboard starting", extra={"port": port})
    try:
        server.run()
    finally:
        voice_link.stop()
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
            if state.get("pid") == os.getpid():
                state_file.unlink()
        except (OSError, ValueError):
            pass
    if not server.started:
        print(f"Could not start the dashboard on port {port} (is something else using it? "
              f"Try: python -m nandi dashboard --port {port + 1})")
        return 1
    return 0
