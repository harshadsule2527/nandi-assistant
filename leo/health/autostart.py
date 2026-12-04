"""Start Leo when you log in to Windows: ``leo autostart on | off | status``.

``on`` puts a shortcut named ``Leo`` in your Startup folder that runs ``leo start`` (voice with
every background feature, restarted if it crashes) in a minimized window, with the Python
you ran it with. It needs no administrator rights, and you can see or remove it in Task
Manager > Startup apps, or with ``leo autostart off``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SHORTCUT = "Leo.lnk"
CODE_ROOT = Path(__file__).resolve().parents[2]
MINIMIZED = 7   # WScript.Shell window style

# Values travel in environment variables: no quoting of paths inside the script.
_CREATE = """
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LEO_LNK)
$s.TargetPath = $env:LEO_TARGET
$s.Arguments = $env:LEO_ARGS
$s.WorkingDirectory = $env:LEO_CWD
$s.WindowStyle = [int]$env:LEO_STYLE
$s.Description = 'Leo: voice-first local assistant'
$s.Save()
"""
_READ = """
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LEO_LNK)
Write-Output $s.TargetPath
Write-Output $s.Arguments
"""


def startup_folder() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _powershell(script: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          env={**os.environ, **env}, capture_output=True, text=True, timeout=60)


def enable(leo_args: list[str], folder: Path | None = None, python: str | None = None) -> Path:
    folder = folder or startup_folder()
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / SHORTCUT
    r = _powershell(_CREATE, {"LEO_LNK": str(link), "LEO_TARGET": python or sys.executable,
                              "LEO_ARGS": subprocess.list2cmdline(["-m", "leo", *leo_args]),
                              "LEO_CWD": str(CODE_ROOT), "LEO_STYLE": str(MINIMIZED)})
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
    r = _powershell(_READ, {"LEO_LNK": str(link)})
    lines = r.stdout.strip().splitlines() if r.returncode == 0 else []
    return link, " ".join(lines) if lines else "(unreadable shortcut)"


def command(action: str, leo_args: list[str]) -> int:
    if os.name != "nt":
        print("leo autostart works on Windows. Elsewhere, run `python -m leo start` from your "
              "desktop's startup applications (or a systemd user service).")
        return 2
    if action == "on":
        try:
            link = enable(leo_args)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            print(f"Autostart not turned on: {exc}")
            return 1
        print(f"Leo will start when you log in: leo {' '.join(leo_args)}, in a minimized window.\n"
              f"  Shortcut: {link}\n  Turn it off with: python -m leo autostart off")
        return 0
    if action == "off":
        print("Autostart turned off." if disable() else "Autostart was already off.")
        return 0
    found = status()
    if found is None:
        print("Autostart is off. Turn it on with: python -m leo autostart on")
    else:
        print(f"Autostart is on: {found[1]}\n  Shortcut: {found[0]}")
    return 0
