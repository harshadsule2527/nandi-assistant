"""Create an isolated environment and optionally install a trusted offline wheel set."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]


def prepare(root: Path, install: bool) -> int:
    env_dir = root / ".venv-training"
    python = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if env_dir.resolve() != env_dir or env_dir.resolve() == Path(sys.prefix).resolve():
        raise ValueError("Run from the assistant interpreter and use a separate local training directory.")
    if not env_dir.exists():
        venv.EnvBuilder(with_pip=True).create(env_dir)
    if not (env_dir / "pyvenv.cfg").is_file() or not python.is_file():
        raise ValueError("Existing .venv-training is incomplete. Left it unchanged.")

    # The training interpreter must not inherit the assistant's site packages.
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("PIP_", "UV_", "PYTHON", "VIRTUAL_ENV", "NANDI_"))}
    env.update(UV_OFFLINE="1", PIP_NO_INDEX="1", PYTHONNOUSERSITE="1", HF_HUB_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1")
    check = ("import pathlib,sys,site; "
             "sys.exit(0 if pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]) "
             "and sys.prefix != sys.base_prefix and not site.ENABLE_USER_SITE else 1)")
    cfg = (env_dir / "pyvenv.cfg").read_text(encoding="utf-8").lower().splitlines()
    if "include-system-site-packages = false" not in cfg or subprocess.run(
            [str(python), "-I", "-c", check, str(env_dir)], cwd=root, env=env).returncode:
        raise ValueError("Training environment isolation check failed.")
    print("Isolated training interpreter:", python, flush=True)
    if install:
        wheels = root / "training/wheels"
        if wheels.resolve() != wheels or not any(wheels.glob("*.whl")):
            raise ValueError("No local wheel bundle in training/wheels. Nothing installed.")
        uv = shutil.which("uv")
        if not uv:
            raise ValueError("Local uv executable missing. Nothing installed.")
        subprocess.run([uv, "pip", "install", "--offline", "--no-index", "--no-cache",
                        "--no-config", "--no-python-downloads", "--only-binary", ":all:",
                        "--python", str(python), "--find-links", str(wheels),
                        "torch", "transformers", "peft", "accelerate", "bitsandbytes"],
                       cwd=root, env=env, check=True)
    return subprocess.run([str(python), "-m", "nandi", "model", "check", "--probe-gpu"],
                          cwd=root, env=env).returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-wheels", action="store_true",
                        help="install from training/wheels only, with all dependencies supplied locally")
    try:
        sys.exit(prepare(ROOT, parser.parse_args().install_wheels))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
