"""Tool-calling eval: does a request reach the right tool with the right arguments?

Each case in ``evals/tool_calls.jsonl`` is something a user might say plus the
tool (or no tool) Nandi should pick. The eval asks the orchestrator what it
WOULD do (``Orchestrator.preview``) and scores the answer. Nothing is ever
executed: tools are built over a throwaway sandbox folder with a fixed list of
apps, and only their matching / argument conversion runs.

    python -m nandi eval                                  # the configured model
    python -m nandi eval --models qwen2.5:3b,qwen3:4b     # compare models
    python -m nandi eval --category reminders --show-passes

A case looks like:
    {"id": "rem-1", "category": "reminders", "say": "remind me to call mom in 10 minutes",
     "tool": "reminders", "args": {"op": "create", "body": "call mom"}}
``tool`` is null when Nandi should simply answer. ``args`` values are matched
loosely: a string must appear (case-insensitively) in the actual value, a list
means "any of these", other values must be equal.
"""

from __future__ import annotations

import json
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("nandi.evals")

# Apps the sandbox pretends are installed, so results don't depend on this PC.
SANDBOX_APPS = ["Spotify", "Google Chrome", "Visual Studio Code", "Word", "Excel", "Discord",
                "Steam", "VLC media player", "WhatsApp", "Microsoft Edge"]
SANDBOX_COMMANDS = ["ipconfig", "whoami", "hostname", "systeminfo", "tasklist", "ping", "git status"]


class _NoSystem:
    """Stands in for the Windows backend of ``SystemControlTool`` and the vision model of
    ``ScreenReadTool``: the eval only previews calls, so touching the real volume or screen
    would be a bug."""

    def __getattr__(self, name):
        raise AssertionError(f"the eval must not run system calls ({name})")


@dataclass
class CaseResult:
    id: str
    category: str
    say: str
    expected_tool: str | list | None
    route: str
    tool: str | None
    args: dict | None
    tool_ok: bool
    args_ok: bool
    seconds: float
    text: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.tool_ok and self.args_ok


@dataclass
class EvalReport:
    model: str
    results: list[CaseResult] = field(default_factory=list)

    def _rate(self, items: list[CaseResult], attr: str = "ok") -> float:
        return 100.0 * sum(1 for r in items if getattr(r, attr)) / len(items) if items else 0.0

    def summary(self) -> dict:
        modelled = [r for r in self.results if r.route == "model"]
        times = sorted(r.seconds for r in modelled)
        by_category = {}
        for cat in sorted({r.category for r in self.results}):
            items = [r for r in self.results if r.category == cat]
            by_category[cat] = {"cases": len(items), "pass_pct": round(self._rate(items), 1)}
        return {
            "model": self.model,
            "cases": len(self.results),
            "pass_pct": round(self._rate(self.results), 1),
            "tool_choice_pct": round(self._rate(self.results, "tool_ok"), 1),
            "fast_path_cases": sum(1 for r in self.results if r.route == "fast"),
            "model_cases": len(modelled),
            "model_pass_pct": round(self._rate(modelled), 1),
            "model_median_secs": round(statistics.median(times), 2) if times else 0.0,
            "model_p90_secs": round(times[int(0.9 * (len(times) - 1))], 2) if times else 0.0,
            "by_category": by_category,
        }

    def as_dict(self) -> dict:
        return {"summary": self.summary(), "results": [asdict(r) for r in self.results]}


def load_cases(path: Path) -> list[dict]:
    cases = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            case = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"{path}:{n}: not valid JSON ({exc})") from exc
        if "say" not in case or "tool" not in case:
            raise ValueError(f"{path}:{n}: a case needs 'say' and 'tool'")
        case.setdefault("id", f"case-{n}")
        case.setdefault("category", "general")
        cases.append(case)
    return cases


def _value_matches(expected, actual) -> bool:
    if isinstance(expected, list):
        return any(_value_matches(e, actual) for e in expected)
    if isinstance(expected, str):
        return actual is not None and expected.lower() in str(actual).lower()
    return expected == actual


def args_match(expected: dict | None, actual: dict | None) -> bool:
    if not expected:
        return True
    if actual is None:
        return False
    return all(_value_matches(want, actual.get(key)) for key, want in expected.items())


def sandbox_orchestrator(config, backend, workdir: Path, *, web_enabled: bool = True):
    """An orchestrator whose tools see only a throwaway folder and a fixed app list."""
    from ..memory import LongTermMemory, MemoryStore
    from ..memory.embeddings import HashingEmbedder
    from ..orchestrator import Orchestrator
    from ..tools import ToolRegistry
    from ..tools.app_index import AppEntry, AppIndex
    from ..tools.app_launch import AppLaunchTool
    from ..tools.calendar_read import CalendarReadTool
    from ..tools.clock import ClockTool
    from ..tools.coding_agent import CodingAgentTool
    from ..tools.command_runner import CommandRunnerTool
    from ..tools.file_lookup import FileLookupTool
    from ..tools.file_ops import FileOpsTool
    from ..tools.fuzzy import normalize
    from ..tools.memory_tools import ForgetTool, RecallTool, RememberTool
    from ..tools.open_file import OpenFileTool
    from ..tools.permissions import Permissions
    from ..tools.reminders import ReminderStore, RemindersTool
    from ..tools.screen_read import ScreenReadTool, VisionSettings
    from ..tools.system_control import SystemControlTool
    from ..tools.app_usage import AppUsageTool
    from ..tools.morning_brief import BriefSettings, MorningBriefTool
    from ..tools.desktop_click import DesktopClickTool
    from ..usage.tracker import UsageStore
    from ..tools.web import OpenWebsiteTool, WebSettings, WebTool
    from ..tools.write_document import WriteDocumentTool

    workdir = Path(workdir)
    docs = workdir / "Nandi"
    docs.mkdir(parents=True, exist_ok=True)
    perms = Permissions({
        "filesystem": {"allow_read": [str(workdir)], "allow_write": [str(docs)], "documents_dir": str(docs)},
        "commands": {"allow": SANDBOX_COMMANDS},
        "coding": {"repos": {"nandi": str(workdir / "nandi-repo"), "website": str(workdir / "website-repo")}},
    }, workdir)
    apps = AppIndex(background=False, scanners=[lambda: {
        normalize(name): AppEntry(name, f"sandbox:{name}", "startapps") for name in SANDBOX_APPS}])
    ltm = LongTermMemory(workdir / "ltm.db", HashingEmbedder())

    # Same order as nandi.tools.build_registry: order decides who claims a phrase.
    registry = ToolRegistry([
        RemindersTool(ReminderStore(workdir / "reminders.db")),
        FileLookupTool(perms),
        CalendarReadTool(ics_path=""),
        ClockTool(),
        MorningBriefTool(BriefSettings()),  # previewed only: reads nothing
        # Offer web tools by default. Preview never fetches anything.
        WebTool(WebSettings(enabled=web_enabled)),
        OpenWebsiteTool(WebSettings(), finder=lambda b: f"sandbox:{b}", profiles=lambda b: {}),
        ScreenReadTool(VisionSettings(), backend=_NoSystem()),  # previewed only: never looks
        AppUsageTool(UsageStore(workdir / "usage.db")),  # empty: nothing recorded in the sandbox
        DesktopClickTool(perms, backend=_NoSystem(), own_pids=set()),  # previewed only: never clicks
        OpenFileTool(perms),
        AppLaunchTool(perms, index=apps),
        WriteDocumentTool(perms, index=apps),
        CommandRunnerTool(perms),
        FileOpsTool(perms),
        CodingAgentTool(perms, model="sandbox", runner=lambda *a: (0, ""), background=False),
        SystemControlTool(backend=_NoSystem()),  # previewed only: the backend is never called
        ForgetTool(ltm),
        RememberTool(ltm),
        RecallTool(ltm),
    ])
    return Orchestrator(config, backend, MemoryStore(workdir / "memory.db"),
                        registry=registry, permissions=perms, adaptive=True)


def run_eval(orchestrator, cases: list[dict], model: str = "", progress=None) -> EvalReport:
    report = EvalReport(model or getattr(orchestrator.backend, "model", orchestrator.backend.name))
    for case in cases:
        start = time.perf_counter()
        route, tool, args, text, error = "error", None, None, "", ""
        try:
            decision = orchestrator.preview(case["say"])
            route, tool, args, text = decision.route, decision.tool, decision.args, decision.text
            if not decision.valid:
                error = "model made an unusable call"
        except Exception as exc:  # noqa: BLE001 - one bad case must not end the run
            error = str(exc)
        wanted = case["tool"] if isinstance(case["tool"], list) else [case["tool"]]
        tool_ok = not error and tool in wanted
        result = CaseResult(
            id=case["id"], category=case["category"], say=case["say"], expected_tool=case["tool"],
            route=route, tool=tool, args=args, tool_ok=tool_ok,
            args_ok=tool_ok and args_match(case.get("args"), args),
            seconds=round(time.perf_counter() - start, 3), text=text[:300], error=error,
        )
        report.results.append(result)
        if progress is not None:
            progress(result)
    return report


def format_report(report: EvalReport, show_passes: bool = False) -> str:
    s = report.summary()
    lines = [
        f"\n== {s['model']} ==",
        f"  passed {s['pass_pct']}% of {s['cases']} cases   (right tool: {s['tool_choice_pct']}%)",
        f"  fast path: {s['fast_path_cases']} cases   model: {s['model_cases']} cases, "
        f"{s['model_pass_pct']}% passed, median {s['model_median_secs']}s, p90 {s['model_p90_secs']}s",
        "  by category: " + ", ".join(f"{c} {v['pass_pct']}%" for c, v in s["by_category"].items()),
    ]
    for r in report.results:
        if r.ok and not show_passes:
            continue
        mark = "ok  " if r.ok else "FAIL"
        got = r.tool or "(answered)"
        detail = "" if r.ok else f"  expected {r.expected_tool or '(answer)'}"
        if not r.ok and r.tool_ok:
            detail = f"  wrong args: {json.dumps(r.args, default=str)[:160]}"
        if r.error:
            detail += f"  [{r.error[:120]}]"
        lines.append(f"  {mark} {r.id:<10} [{r.route:<5}] \"{r.say}\" -> {got}{detail}")
    return "\n".join(lines)


def format_comparison(reports: list[EvalReport]) -> str:
    rows = [("model", "pass %", "right tool %", "model-route pass %", "median s", "p90 s")]
    for report in reports:
        s = report.summary()
        rows.append((s["model"], str(s["pass_pct"]), str(s["tool_choice_pct"]),
                     str(s["model_pass_pct"]), str(s["model_median_secs"]), str(s["model_p90_secs"])))
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(row, widths)) for row in rows)


def main(config, models: list[str] | None = None, cases_path: str | None = None,
         category: str | None = None, limit: int | None = None, show_passes: bool = False,
         think: bool | None = None, out_dir: str | None = None) -> int:
    from ..models.ollama_backend import OllamaBackend

    path = Path(cases_path) if cases_path else config.root / "evals" / "tool_calls.jsonl"
    cases = load_cases(path)
    if category:
        cases = [c for c in cases if c["category"] == category]
    if limit:
        cases = cases[:limit]
    if not cases:
        print("No cases to run.")
        return 1

    o = config.get("models", "ollama", default={})
    models = models or [o.get("model", "qwen2.5:7b-instruct")]
    out = Path(out_dir) if out_dir else config.root / "evals" / "results"
    reports = []
    for model in models:
        backend = OllamaBackend(host=o.get("host", "http://localhost:11434"), model=model,
                                keep_alive=o.get("keep_alive", "30m"),
                                think=o.get("think", None) if think is None else think,
                                num_ctx=int(o.get("num_ctx", 0) or 0),
                                num_gpu=int(o.get("num_gpu", 0) or 0))
        if not backend.available():
            print(f"Ollama isn't reachable at {backend.host}. Start it and try again.")
            return 1
        print(f"[{model}] loading model, then running {len(cases)} cases...", flush=True)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            orch = sandbox_orchestrator(config, backend, Path(tmp))
            try:
                orch.warmup()  # so the first case isn't timed against a cold model load
                report = run_eval(orch, cases, model=model,
                                  progress=lambda r: print("." if r.ok else "x", end="", flush=True))
            finally:
                orch.close()
                for tool in orch.registry.tools:
                    for attr in ("store", "ltm"):
                        handle = getattr(tool, attr, None)
                        if handle is not None:
                            try:
                                handle.close()
                            except Exception:  # noqa: BLE001 - shared handles close once
                                pass
        print(format_report(report, show_passes))
        reports.append(report)
        out.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch if ch.isalnum() or ch in "-." else "_" for ch in model)
        (out / f"{safe}.json").write_text(json.dumps(report.as_dict(), indent=2, default=str),
                                          encoding="utf-8")
    if len(reports) > 1:
        print("\n" + format_comparison(reports))
    print(f"\nFull results: {out}")
    return 0
