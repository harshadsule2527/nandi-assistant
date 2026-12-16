"""Start Nandi when you log in to Windows: ``nandi autostart on | off | status``.

``on`` puts a shortcut named ``Nandi`` in your Startup folder that runs ``nandi start`` (voice with
every background feature, restarted if it crashes) in a minimized window, with the project's
``.venv`` Python (or the one you ran it with, when there is no venv). It needs no administrator rights, and you can see or remove it in Task
Manager > Startup apps, or with ``nandi autostart off``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SHORTCUT = "Nandi.lnk"
CODE_ROOT = Path(__file__).resolve().parents[2]
MINIMIZED = 7   # WScript.Shell window style

# Values travel in environment variables: no quoting of paths inside the script.
_CREATE = """
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:NANDI_LNK)
$s.TargetPath = $env:NANDI_TARGET
$s.Arguments = $env:NANDI_ARGS
$s.WorkingDirectory = $env:NANDI_CWD
$s.WindowStyle = [int]$env:NANDI_STYLE
$s.Description = 'Nandi: voice-first local assistant'
$s.Save()
"""
_READ = """
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:NANDI_LNK)
Write-Output $s.TargetPath
Write-Output $s.Arguments
"""


def startup_folder() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _powershell(script: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          env={**os.environ, **env}, capture_output=True, text=True, timeout=60)


def enable(nandi_args: list[str], folder: Path | None = None, python: str | None = None) -> Path:
    folder = folder or startup_folder()
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / SHORTCUT
    from .supervisor import project_python

    # The project's venv, even when `autostart on` was typed with the system Python.
    r = _powershell(_CREATE, {"NANDI_LNK": str(link), "NANDI_TARGET": python or project_python(),
                              "NANDI_ARGS": subprocess.list2cmdline(["-m", "nandi", *nandi_args]),
                              "NANDI_CWD": str(CODE_ROOT), "NANDI_STYLE": str(MINIMIZED)})
    if r.returncode != 0 or not link.exists():
        raise RuntimeError(f"couldn't create the Startup shortcut: {(r.stderr or r.stdout).strip()}")
    return link


def disable(folder: Path | None = None) -> bool:
    link = (folder or startup_folder()) / SHORTCUT
    if not link.exists():
        return False
    link.unlink()
    return True


def status(folder: Path | None = None) -> tuple[Path, str] | None:
    """(shortcut, the command it runs), or None when autostart is off."""
    link = (folder or startup_folder()) / SHORTCUT
    if not link.exists():
        return None
    r = _powershell(_READ, {"NANDI_LNK": str(link)})
    lines = r.stdout.strip().splitlines() if r.returncode == 0 else []
    return link, " ".join(lines) if lines else "(unreadable shortcut)"


def command(action: str, nandi_args: list[str]) -> int:
    if os.name != "nt":
        print("nandi autostart works on Windows. Elsewhere, run `python -m nandi start` from your "
              "desktop's startup applications (or a systemd user service).")
        return 2
    if action == "on":
        try:
            link = enable(nandi_args)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            print(f"Autostart not turned on: {exc}")
            return 1
        print(f"Nandi will start when you log in: nandi {' '.join(nandi_args)}, in a minimized window.\n"
              f"  Shortcut: {link}\n  Turn it off with: python -m nandi autostart off")
        return 0
    if action == "off":
        print("Autostart turned off." if disable() else "Autostart was already off.")
        return 0
    found = status()
    if found is None:
        print("Autostart is off. Turn it on with: python -m nandi autostart on")
    else:
        print(f"Autostart is on: {found[1]}\n  Shortcut: {found[0]}")
        if not runs_nandi_start(found[1]):
            print("  This shortcut runs Nandi without `nandi start`, so it isn't restarted if it "
                  "crashes\n  and adopted improvements don't switch over. Fix it with: "
                  "python -m nandi autostart on")
    return 0


def runs_nandi_start(shortcut_command: str) -> bool:
    """Whether a shortcut's command (``status()``) is ``nandi start``. Shortcuts made before
    autostart ran ``nandi start`` ran ``nandi voice`` unsupervised."""
    words = shortcut_command.split()
    return any(words[i:i + 3] == ["-m", "nandi", "start"] for i in range(len(words)))
