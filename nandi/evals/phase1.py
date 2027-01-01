"""Phase 1. Offline, synthetic, single-decision comparisons. Never execute a tool."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .. import privacy
from ..config import Config, _DEFAULT_NANDI_TOML
from ..memory import LongTermMemory, MemoryStore
from ..memory.embeddings import HashingEmbedder
from ..models.base import ToolCall
from ..models.ollama_backend import OllamaBackend, is_cloud_model
from ..orchestrator.orchestrator import AGENT_GUIDE, Orchestrator
from ..tools import build_registry
from ..tools.checkpoint import CheckpointTool
from ..tools.projects import ProjectsTool
from ..tools.reply_preferences import ReplyPreferencesTool
from ..voice_pipecat import VOICE_STYLE
from .tool_calls import args_match, load_cases

EVALS = Path(__file__).resolve().parents[2] / "evals"
MODELS = ("qwen3:4b-instruct", "qwen2.5:7b-instruct", "qwen3-coder:30b")
OPTIONS = dict(num_ctx=4096, think=False)
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def cases(with_holdout=False):
    files = ["phase1.jsonl"]
    if with_holdout:
        files.append("phase2_holdout.jsonl")
    items = [json.loads(line) for name in files
             for line in (EVALS / name).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not items or len({c["id"] for c in items}) != len(items):
        raise ValueError("Expected unique benchmark case IDs")
    for case in items:
        for pattern in case.get("need", []) + case.get("avoid", []):
            re.compile(pattern)
    return items


def failures(case, text, calls):
    """Objective checks plus explicitly labelled heuristics, without an LLM judge."""
    reasons = []
    text = " ".join(text.strip().replace("’", "'").split())
    if "call" in case:
        if len(calls) != 1 or calls[0].name != case["call"]:
            return ["wrong or missing tool"]
        if calls[0].arguments != case["args"]:
            reasons.append("argument mismatch")
        return reasons
    if calls:
        reasons.append("unexpected tool")
    if not text:
        return reasons + ["empty answer"]
    if len(text.split()) > case.get("max_words", 1000):
        reasons.append("too long")
    for key, required in (("need", True), ("avoid", False)):
        for pattern in case.get(key, []):
            if bool(re.search(pattern, text, re.I)) != required:
                reasons.append(("missing " if required else "matched ") + pattern)
    return reasons


@contextmanager
def sandbox(host):
    """Use shipped defaults and isolated databases. No user settings, MCP or jobs."""
    if not privacy.local_url(host):
        raise privacy.PrivacyError("Benchmark requires a local server")
    with tempfile.TemporaryDirectory(prefix="nandi-phase1-") as tmp:
        root = Path(tmp)
        data = tomllib.loads(_DEFAULT_NANDI_TOML)
        privacy.apply_policy(data)
        data["models"]["ollama"].update(host=host, hinglish_chat=False)
        config = Config(data, root)
        (root / "config").mkdir()
        (root / "config/permissions.toml").write_text("", encoding="utf-8")
        memory = MemoryStore(root / "history.db")
        ltm = LongTermMemory(":memory:", HashingEmbedder())
        registry = build_registry(config, ltm=ltm, memory=memory)
        registry.register(CheckpointTool(memory))
        registry.register(ProjectsTool(memory))
        registry.register(ReplyPreferencesTool(config, memory))
        orch = Orchestrator(config, None, memory, registry=registry, adaptive=True)
        try:
            yield orch
        finally:
            orch.close()
            ltm.close()


def prompts(orch, items):
    """Prepare once so each model sees identical context, including retrieved facts."""
    result = []
    for case in items:
        history = case.get("history", [])
        if len(history) % 2:
            raise ValueError("History must contain complete turns")
        # Each question gets a fresh store. Only the tool descriptions are exposed.
        facts = LongTermMemory(":memory:", HashingEmbedder())
        try:
            for fact in case.get("facts", []):
                facts.add(fact)
            orch.ltm = facts
            system = orch._system_text(case["say"], VOICE_STYLE, AGENT_GUIDE)
        finally:
            orch.ltm = None
            facts.close()
        messages = [{"role": "system", "content": system}]
        messages.extend({"role": ("user", "assistant")[i % 2], "content": t}
                        for i, t in enumerate(history))
        messages.append({"role": "user", "content": case["say"]})
        result.append((case, messages))
    return result


def routing(orch, source):
    """Separate the rule-based routes from decisions that still need inference."""
    if orch.backend is not None:
        raise ValueError("Routing audit requires a model-free sandbox")
    available = set(orch.registry.names())
    audit = []
    for case in source:
        wanted = case["tool"] if isinstance(case["tool"], list) else [case["tool"]]
        disabled = case["tool"] is not None and not available.intersection(wanted)
        decision = orch.preview(case["say"])
        if disabled:
            outcome = ("policy_response" if decision.tool == "local_only" else
                       "restricted_fallback" if not decision.tool else "misroute")
        elif not decision.tool:
            outcome = ("local_reply" if decision.text else "chat") if None in wanted else "needs_model"
        elif decision.tool in wanted and args_match(case.get("args"), decision.args):
            outcome = "matched"
        else:
            outcome = "misroute"
        audit.append({"id": case["id"], "outcome": outcome, "matched_tool": decision.tool,
                      "expected": wanted})
    return audit


def summarize(entry, items):
    scored = [r for r in entry["results"] if not r["error"]]
    groups = {}
    for case in items:
        group = case["id"].split("-")[0]
        counts = groups.setdefault(group, {"passed": 0, "completed": 0, "planned": 0})
        counts["planned"] += 1
    for row in scored:
        group = groups[row["id"].split("-")[0]]
        group["completed"] += 1
        group["passed"] += int(not row["problems"])
    first = [r["first_s"] for r in scored if r["first_s"] is not None]
    times = sorted(r["total_s"] for r in scored)
    return {"by_category": groups, "passed": sum(not r["problems"] for r in scored),
            "completed": len(scored), "planned": len(items),
            "first_median_s": round(statistics.median(first), 3) if first else None,
            "total_median_s": round(statistics.median(times), 3) if times else None,
            "total_p90_s": times[(9 * len(times) - 1) // 10] if times else None}


def add_routing(report, orch):
    # _stream_step supplies the agent's settings, overriding backend defaults.
    report["settings"] = {**OPTIONS, "temperature": orch.agent_temperature,
                          "num_predict": orch.agent_num_predict, "warmup_num_predict": 1,
                          "warmup_temperature": 0, "memory": "synthetic, hashing",
                          "tool_execution": False, "model_switching": False}
    report["routing"] = routing(orch, load_cases(EVALS / "tool_calls.jsonl"))
    report["route_counts"] = dict(Counter(r["outcome"] for r in report["routing"]))
    report["direct_cases"] = [case["id"] for case in report["cases"]
                              if orch.preview(case["say"]).tool]


def privacy_checks():
    """Exercise the live Python hook using simulated events. No external calls."""
    checks = {}
    for event, args in (("socket.getaddrinfo", ("example.invalid", 443)),
                        ("socket.connect", (None, ("203.0.113.7", 443))),
                        ("socket.sendto", (None, ("203.0.113.7", 53))),
                        ("socket.bind", (None, ("0.0.0.0", 8765)))):
        try:
            sys.audit(event, *args)
        except PermissionError:
            checks[event] = True
        else:
            raise privacy.PrivacyError(f"Expected local-only policy to reject {event}")
    return checks


def markdown(report):
    """Summarize automatic checks separately from subjective review."""
    def value(x):
        return "—" if x is None else str(x)

    lines = ["# Nandi model comparison", "", f"Run started {report['started']}", "",
             "Each model receives the same synthetic conversations and local tool descriptions. "
             "Tool calls are proposals only. A check can miss a bad answer or reject a valid paraphrase.",
             "", "| Model | Status | Passed / planned | Completed | Warmup (s) | First output median (s) "
             "| Total median (s) | Total p90 (s) |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for entry in report["models"]:
        s = entry["summary"]
        lines.append(f"| {entry['name']} | {entry['status']} | {s['passed']} / {s['planned']} "
                     f"| {s['completed']} | {value(entry.get('warmup_s'))} | {value(s['first_median_s'])} "
                     f"| {value(s['total_median_s'])} | {value(s['total_p90_s'])} |")
    lines += ["", "Latency excludes warmup and inference errors. First output is the first chunk Nandi "
              "can parse, including tool calls. Timings exclude speech input and playback.",
              "", "## Host resources", "",
              "| Model | Mean CPU (%) | Peak RAM (MiB) | Peak GPU memory (MiB) |",
              "|---|---:|---:|---:|"]
    for entry in report["models"]:
        host = entry["host"]
        lines.append(f"| {entry['name']} | {value(host['cpu_mean_pct'])} | {value(host['peak_ram_mib'])} "
                     f"| {value(host['peak_vram_mib'])} |")
    lines += ["", "Samples include other processes and model loading. Missing sensors show a dash.",
              "", "## Checks by category", ""]
    names = [m["name"] for m in report["models"]]
    lines += ["| Category | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    for group in report["models"][0]["summary"]["by_category"]:
        counts = [m["summary"]["by_category"][group] for m in report["models"]]
        lines.append(f"| {group} | " + " | ".join(f"{x['passed']}/{x['planned']}" for x in counts) + " |")
    lines += ["", "## Cases to review", "",
              "The companion JSON includes prompts, replies, tool arguments and reasons for flags.", ""]
    for entry in report["models"]:
        flagged = [r["id"] for r in entry["results"] if r["problems"]]
        lines.append(f"- **{entry['name']}** — " + (", ".join(flagged) or "No recorded flags"))
    lines += ["", "## Local routing", "", "These counts describe the legacy cases before inference. "
              "They do not contribute to the model scores.", ""]
    lines.extend(f"- {key.replace('_', ' ').capitalize()} — {count}"
                 for key, count in report["route_counts"].items())
    lines += ["", "Restricted fallback means a tool was unavailable and the phrase had no explicit "
              "policy response. The language model may still answer in text.", ""]
    return "\n".join(lines)


def finish_report(path, report):
    for entry in report["models"]:
        summary = entry["summary"] = summarize(entry, report["cases"])
        print(f"{entry['name']} ({entry['status']})  checks passed {summary['passed']} / "
              f"{summary['planned']}  completed {summary['completed']}  "
              f"median {summary['total_median_s']}s  p90 {summary['total_p90_s']}s")
    print("Routing:", report["route_counts"])
    write(path, report)
    path.with_suffix(".md").write_text(markdown(report), encoding="utf-8")


class Resources:
    """Host-wide samples including the model runner. Missing sensors yield null."""
    def __init__(self):
        self.stop = threading.Event()
        self.cpu, self.ram, self.vram = [], [], []
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def sample(self):
        try:
            import psutil
        except ImportError:
            psutil = None
        gpu = shutil.which("nvidia-smi")
        if psutil:
            psutil.cpu_percent()
        while not self.stop.is_set():
            if psutil:
                ram = psutil.virtual_memory()
                if self.ram:
                    self.cpu.append(psutil.cpu_percent())
                self.ram.append((ram.total - ram.available) // 2**20)
            if gpu:
                try:
                    out = subprocess.check_output(
                        [gpu, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                        timeout=4, creationflags=HIDDEN, stderr=subprocess.DEVNULL)
                    self.vram.append(sum(int(x) for x in out.splitlines()))
                except (OSError, subprocess.SubprocessError, ValueError):
                    gpu = None
            self.stop.wait(1)

    def finish(self):
        self.stop.set()
        self.thread.join(6)
        return {"cpu_mean_pct": round(statistics.mean(self.cpu), 1) if self.cpu else None,
                "peak_ram_mib": max(self.ram, default=None),
                "peak_vram_mib": max(self.vram, default=None), "cpu_samples": len(self.cpu),
                "ram_samples": len(self.ram), "vram_samples": len(self.vram)}


@contextmanager
def local_server():
    """Use a separate Ollama process so benchmarks never unload the user's model."""
    if not privacy.active():
        raise privacy.PrivacyError("Activate the network guard first")
    exe = shutil.which("ollama")
    if not exe:
        raise RuntimeError("Local Ollama executable missing")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = f"http://127.0.0.1:{sock.getsockname()[1]}"
    env = dict(os.environ, OLLAMA_HOST=host, OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL="1",
               OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_NOPRUNE="1")
    with subprocess.Popen([exe, "serve"], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          creationflags=HIDDEN) as proc:
        try:
            backend = OllamaBackend(host, "")
            deadline = time.monotonic() + 90
            while proc.poll() is None and time.monotonic() < deadline:
                if backend.available():
                    yield host
                    return
                time.sleep(0.5)
            raise RuntimeError("Temporary local Ollama did not start")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()


def measure(orch, specs, case, messages):
    start = time.perf_counter()
    first, chunks, calls = None, [], []
    error = ""
    try:
        for item in orch._stream_step(messages, specs, case["say"], model_opts={"model": orch.backend.model}):
            if first is None:
                first = round(time.perf_counter() - start, 3)
            if isinstance(item, ToolCall):
                calls.append(item)
            else:
                chunks.append(item)
    except (OSError, RuntimeError, ValueError) as exc:
        error = str(exc)[:300]
    elapsed = round(time.perf_counter() - start, 3)
    text = "".join(chunks).strip()
    problems = ["inference error"] if error else failures(case, text, calls)
    return {"id": case["id"], "text": text, "calls": [c.as_dict() for c in calls],
            "first_s": first, "total_s": elapsed, "problems": problems, "error": error}


def write(path, report):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def compare(host, models, output, *, with_holdout=False):
    items = cases(True) if with_holdout else cases()
    report = {"started": datetime.now().isoformat(timespec="seconds"), "settings": OPTIONS,
              "cases": items, "models": []}
    with sandbox(host) as orch:
        add_routing(report, orch)
        specs = orch.registry.function_specs()
        prepared = prompts(orch, items)
        report["functions"] = [s["function"]["name"] for s in specs]
        report["tools"] = orch.registry.names()
        for model in models:
            print(f"{model} loading", flush=True)
            backend = OllamaBackend(host, model, timeout=240, temperature=0, keep_alive="5m", **OPTIONS)
            orch.backend = backend
            rows = []
            entry = {"name": model, "results": rows, "status": "loading"}
            report["models"].append(entry)
            write(output, report)
            monitor = Resources()
            monitor.thread.start()
            try:
                if not backend.has_model(model):
                    raise RuntimeError("Model not installed or server unavailable")
                start = time.perf_counter()
                list(backend.generate_with_tools(
                    [{"role": "system", "content": prepared[0][1][0]["content"]},
                     {"role": "user", "content": "Hi"}], specs, num_predict=1))
                entry["warmup_s"] = round(time.perf_counter() - start, 3)
                entry["status"] = "running"
                print(f"  warmup {entry['warmup_s']}s", flush=True)
                for case, messages in prepared:
                    row = measure(orch, specs, case, messages)
                    rows.append(row)
                    write(output, report)
                    print(f"  {case['id']} {row['total_s']}s "
                          f"{'check' if row['problems'] else 'pass'}", flush=True)
                    if len(rows) >= 3 and all(x["error"] for x in rows[-3:]):
                        raise RuntimeError("Three consecutive inference errors")
                entry["status"] = "errors" if any(r["error"] for r in rows) else "complete"
            except (RuntimeError, OSError, ValueError) as exc:
                entry.update(status="failed", error=str(exc)[:300])
                print(f"  {exc}", flush=True)
            finally:
                entry["host"] = monitor.finish()
                write(output, report)
                try:
                    backend.unload(model, wait_secs=30)
                except (RuntimeError, OSError, ValueError) as exc:
                    print(f"  unload: {exc}", flush=True)
    return report


def main(config, models=None, *, with_holdout=False):
    if not config.get("privacy", "local_only") or not privacy.active():
        raise privacy.PrivacyError("Phase 1 requires local-only mode")
    selected = [m.strip() for m in models.split(",")] if models else MODELS
    if any(not m or is_cloud_model(m) for m in selected):
        raise privacy.PrivacyError("Select installed local models only")
    checks = privacy_checks()
    prefix = "phase2" if with_holdout else "phase1"
    output = EVALS / "results" / datetime.now().strftime(prefix + "-%Y%m%d-%H%M%S-%f.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Results: {output}", flush=True)
    try:
        with local_server() as host:
            report = compare(host, selected, output, with_holdout=with_holdout)
    except (RuntimeError, OSError) as exc:
        print(f"Benchmark stopped: {exc}")
        return 1
    report["network_guard_checks"] = checks
    finish_report(output, report)
    return int(any(m["status"] != "complete" for m in report["models"]))
