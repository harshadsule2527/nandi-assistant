"""``nandi audit``: list every documented function and exercise the safe ones.

Part A of the system-audit spec (.kiro/specs/system-audit-voice-fix). It reads the
commands tables in README.md and the checklist in IMPLEMENTATION_PLAN.md, and writes one
defect-register row per documented function:

    id, function, source, how_exercised, observed, verdict, fix, measured

verdict is ``pass`` | ``fail`` | ``not-testable`` | ``manual``. Nothing that acts on the PC
(browser, files, apps, the microphone, long jobs, anything that changes state) is run: those
rows get ``not-testable`` or ``manual`` with the reason. The rest run as a subprocess with
an overlay that uses the mock backend and turns [improve] and [research] off, so an audit
can't start a trial, go online or need Ollama.

Stdlib only, like ``nandi chat``. Audit output is redacted before it is shown or saved.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from .logging_setup import get_logger
from .redact import redact

log = get_logger("nandi.audit_run")

VERDICTS = ("pass", "fail", "not-testable", "manual")

# Read-only commands that are safe to run for real (nothing is written outside Nandi's own
# telemetry, nothing goes online, no mic or PC action). Anything not listed here is only
# checked to be registered (`--help`).
SAFE_RUN = frozenset({
    "version", "health", "status", "usage", "diagnose list", "snapshot list",
    "improve", "improve cases", "research", "stt status", "voice --check", "privacy",
})

# Why a command isn't run, by its first word. A human is needed ("manual") or it acts on
# the PC, goes online, runs for long, or changes state ("not-testable").
MANUAL = {
    "start": "needs the owner at the mic; runs the whole of Nandi",
    "voice": "needs the owner at the mic",
    "voice-enroll": "needs the owner's voice",
    "echo-check": "needs the laptop speakers and mic",
    "mic": "changes the real microphone state; check by voice and on the dashboard",
    "stt": "needs the owner to record or review speech",
    "chat": "interactive; exercised through the service in task 2.2",
    "dashboard": "needs a browser to look at the page",
}
NOT_TESTABLE = {
    "autostart": "changes the Windows Startup folder",
    "supervise": "starts and restarts a real Nandi process",
    "serve": "starts a server that stays up (exercised in task 2.2)",
    "notifier": "fires real reminders and toasts",
    "mcp": "starts the configured MCP servers, which act on the PC",
    "eval": "needs Ollama and takes minutes",
    "bench": "needs Ollama and takes minutes",
    "brief": "reads the calendar and may go online",
    "snapshot": "changes saved config and data",
    "diagnose": "needs the heavy model, or hands code to the coding agent",
    "research": "goes online or hands code to the coding agent",
    "improve": "runs trials or changes Nandi itself",
    "pytest": "run once on its own (task 7.1); not nested in an audit",
    "uv": "installs packages",
    "ollama": "downloads models",
}


@dataclass
class Row:
    id: str
    function: str
    source: str
    how_exercised: str
    observed: str
    verdict: str
    fix: str = ""
    measured: str = ""


# --- parsing -------------------------------------------------------------------------------

_CODE = re.compile(r"`([^`]+)`")


def parse_readme_commands(text: str) -> list[tuple[str, str, str]]:
    """Rows of the README tables whose first cell is a command: (command, what it does, anchor).

    The anchor is the nearest heading, as GitHub writes it, for the ``source`` column.
    """
    out: list[tuple[str, str, str]] = []
    heading = ""
    for line in text.splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip().lower()
            heading = re.sub(r"[^a-z0-9 _-]", "", title).replace(" ", "-")
            continue
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        m = _CODE.search(cells[0])
        if not m:
            continue
        cmd = m.group(1).strip()
        if " -m nandi" not in cmd and not cmd.startswith(("uv ", "ollama ", "nandi ")) \
                and " -m pytest" not in cmd:
            continue
        out.append((cmd, cells[1], heading))
    return out


def parse_plan_checklist(text: str) -> list[tuple[str, bool, int]]:
    """Checklist items of the plan: (text, ticked, line number)."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        m = re.match(r"\s*[-*] \[([ xX~])\]\s*(.+)", line)
        if m:
            out.append((_plain(m.group(2)), m.group(1) in "xX", i))
    return out


def _plain(s: str) -> str:
    s = re.sub(r"[*`]", "", s).strip()
    return s if len(s) <= 110 else s[:107].rstrip() + "..."


def nandi_args(cmd: str) -> list[str] | None:
    """The part after ``-m nandi`` (or ``nandi``), or None if this isn't a nandi command."""
    m = re.search(r"(?:-m nandi|^nandi)\b\s*(.*)$", cmd)
    return m.group(1).split() if m else None


def _norm_key(args: list[str]) -> str:
    return " ".join(args)


# --- exercising ----------------------------------------------------------------------------

def overlay_toml() -> str:
    """Mock backend, no self-improvement, no research: an audit can't try or fetch anything."""
    return ('[models]\ndefault = "mock"\n\n[improve]\nenabled = false\n\n[research]\nenabled = false\n')


def _run(args: list[str], env: dict, root: Path, timeout: float) -> tuple[int | None, str, float]:
    t0 = time.monotonic()
    try:
        p = subprocess.run([sys.executable, "-m", "nandi", *args], cwd=root, env=env,
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        text = (p.stdout or "") + (p.stderr or "")
        return p.returncode, text, time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return None, "", time.monotonic() - t0
    except Exception as e:   # noqa: BLE001 - an audit row, never a crash
        return -1, f"{type(e).__name__}: {e}", time.monotonic() - t0


def _short(text: str, n: int = 120) -> str:
    one = " ".join(redact(text).split())
    return one if len(one) <= n else one[: n - 3] + "..."


def exercise(cmd: str, env: dict, root: Path, timeout: float, help_cache: dict, run: bool) -> tuple[str, str, str, str]:
    """(how_exercised, observed, verdict, measured) for one documented command."""
    today = date.today().isoformat()
    args = nandi_args(cmd)
    if args is None:
        word = cmd.split()[0] if cmd.split() else cmd
        if "pytest" in cmd:
            word = "pytest"
        why = NOT_TESTABLE.get(word, "not a nandi command; outside the audit")
        return "not run", why, "not-testable", ""
    if not args:
        return "not run", "bare command", "not-testable", ""
    if args[0] == "audit":
        return "this run", "the audit itself is running", "pass", today
    first = args[0]
    placeholder = any("<" in a or ">" in a for a in args)
    key = _norm_key(args)
    if run and not placeholder and key in SAFE_RUN:
        code, out, secs = _run(args, env, root, timeout)
        measured = f"{secs:.1f} s, exit {code} ({today})"
        if code == 0:
            return f"ran `nandi {key}` (mock overlay)", _short(out) or "no output", "pass", measured
        if code is None:
            return f"ran `nandi {key}` (mock overlay)", f"no result within {timeout:.0f} s", "fail", measured
        return f"ran `nandi {key}` (mock overlay)", f"exit {code}: {_short(out)}", "fail", measured
    registered = ""
    if run:
        if first not in help_cache:
            code, out, _ = _run([first, "--help"], env, root, timeout)
            help_cache[first] = (code == 0, _short(out, 60))
        ok, _ = help_cache[first]
        registered = "registered (--help works)" if ok else "NOT registered (--help fails)"
        if not ok:
            return f"`nandi {first} --help`", registered, "fail", today
    if first in MANUAL:
        return "not run (manual)", "; ".join(x for x in (registered, MANUAL[first]) if x), "manual", ""
    why = NOT_TESTABLE.get(first, "acts on the PC or changes state; not run by the audit")
    if placeholder and "show" in args:
        why = "read-only, but needs an existing <id>; run by hand"
    return "not run", "; ".join(x for x in (registered, why) if x), "not-testable", ""


def build_register(root: Path, run: bool = True, timeout: float = 60.0) -> list[Row]:
    readme = (root / "README.md").read_text(encoding="utf-8", errors="replace")
    plan_path = root / "IMPLEMENTATION_PLAN.md"
    plan = plan_path.read_text(encoding="utf-8", errors="replace") if plan_path.exists() else ""

    tmp = None
    env = dict(os.environ)
    if run:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False, encoding="utf-8")
        tmp.write(overlay_toml())
        tmp.close()
        env["NANDI_CONFIG_EXTRA"] = tmp.name   # only for the child processes
    rows: list[Row] = []
    help_cache: dict = {}
    try:
        seen: set[str] = set()
        for cmd, what, anchor in parse_readme_commands(readme):
            if cmd in seen:
                continue
            seen.add(cmd)
            how, observed, verdict, measured = exercise(cmd, env, root, timeout, help_cache, run)
            rows.append(Row(f"D-{len(rows) + 1:03d}", cmd.replace(".venv\\Scripts\\python", "python"),
                            f"README.md#{anchor}", how, observed, verdict, "", measured))
        for item, ticked, line in parse_plan_checklist(plan):
            state = "ticked" if ticked else "open"
            rows.append(Row(f"D-{len(rows) + 1:03d}", item, f"IMPLEMENTATION_PLAN.md:{line}",
                            "not run (plan item)",
                            f"plan says {state}; exercised end to end in task 2.2",
                            "manual", "", ""))
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    return rows


# --- output --------------------------------------------------------------------------------

def to_markdown(rows: list[Row]) -> str:
    def cell(s: str) -> str:
        return s.replace("|", "\\|").replace("\n", " ")

    head = "| id | function | source | how exercised | observed | verdict | fix | measured |\n"
    head += "|---|---|---|---|---|---|---|---|\n"
    body = "".join(
        "| " + " | ".join(cell(str(v)) for v in asdict(r).values()) + " |\n" for r in rows)
    counts = {v: sum(1 for r in rows if r.verdict == v) for v in VERDICTS}
    summary = ", ".join(f"{n} {v}" for v, n in counts.items())
    return f"{head}{body}\n{len(rows)} documented functions: {summary}.\n"


def run_audit(root: Path, json_path: str | None = None, markdown_path: str | None = None,
              run: bool = True, timeout: float = 60.0) -> int:
    """Print the register as markdown; save JSON and markdown if asked. Exit 1 if any row failed."""
    try:
        rows = build_register(root, run=run, timeout=timeout)
    except Exception as e:   # noqa: BLE001
        log.error("audit failed", extra={"error": str(e)})
        print(f"audit failed: {e}")
        return 2
    md = to_markdown(rows)
    # Save first, and print in a way a cp1252 console can't crash on (found 2026-12-17: the
    # plan checklist holds "->" arrows, and print() raised UnicodeEncodeError after the run).
    if markdown_path:
        Path(markdown_path).write_text(md, encoding="utf-8")
    if json_path:
        Path(json_path).write_text(json.dumps([asdict(r) for r in rows], indent=2), encoding="utf-8")
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(md.encode(enc, errors="replace").decode(enc, errors="replace"))
    return 1 if any(r.verdict == "fail" for r in rows) else 0
