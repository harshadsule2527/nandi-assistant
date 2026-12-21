"""``nandi stt train``: tune the speech recogniser to your voice, from your training takes.

1. **Your takes**: every take in ``[stt] train_dir`` (``nandi stt record --train``), plus
   the training sides of your reviewed conversation turns (``stt/turns.py``) and of your
   "Hey Nandi" takes (``nandi stt record --wake``, ``stt/wake.py``); the rest of those are in
   the test set, so never trained on. About a tenth are held back, chosen by a hash of each take's name (the same ones every run), to
   pick the best epoch on speech it never trained on. Your test set is never trained on, and
   it isn't used to pick the epoch either: it only judges the result (step 4).
2. **The GPU**: training needs most of the 6 GB, so it won't start while Nandi is running (it
   would load its chat model back mid-way), and Ollama is asked to unload what it holds.
3. **Training**, in WSL (Ubuntu with NeMo on the GPU, ``[stt] wsl_distro`` and
   ``wsl_python``): ``wsl/train_adapter.py`` adds a small adapter to Parakeet and trains only
   that, then exports the model as int8 ONNX into ``models/asr/nandi-tuned-<when>/``, the
   layout Nandi loads. A few minutes for 20 minutes of speech.
4. **Judging**: your test set (``nandi stt record``) is run through the model Nandi uses now
   and the tuned one, Nandi's own code scoring both (as ``nandi bench`` does), overall and by
   kind, and how often your "Hey Nandi" test takes would wake Nandi. Clearly better means
   fewer words wrong (by ``stt.wer``'s noise margin, 2 points) or waking clearly more often
   (``stt.wake_pct``, 10 points), with neither clearly worse. Otherwise the tuned model is
   deleted.
5. **Adopting**: clearly better, it goes to self-improvement as a candidate setting,
   ``[voice.stt] model`` = the new folder, tried at once the usual way: the whole benchmark
   with and without it, then adopted (by ``[improve] level``), with a snapshot, a switch while
   Nandi is stopped, and probation that undoes it if real use gets worse.

``--dry-run`` does 1-4 on any takes (``--from`` another folder, such as a set-aside session),
then deletes the model: it tests the pipeline, never changes Nandi. Each run is recorded in
``[stt] runs_dir`` (``data/stt/runs/<when>/``): the takes used, the full log, the scores.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..logging_setup import get_logger
from .record import TRAIN_GOALS, _speech_secs, clip_meta, sessions, train_dir
from . import wake
from .turns import conversations_dir, for_training

log = get_logger("nandi.stt.train")

VAL_SHARE = 0.1          # held back to pick the best epoch
MIN_VAL = 5              # ... at least this many takes
MODEL_PREFIX = "nandi-tuned-"
MARK = "@@nandi "        # the WSL script's event lines
INT8_DIFF_WARN = 0.6     # int8 encoder vs PyTorch, relative. Normal is 0.3-0.4: Phase 0's export
                         # of the unchanged model was 0.38 apart and identical to sherpa-onnx's
                         # release, which Nandi uses (2026-12-11); the first tuned model, 0.29.
SCRIPT = Path(__file__).resolve().parent / "wsl" / "train_adapter.py"
DEFAULTS = {"wsl_distro": "Ubuntu-24.04", "wsl_python": "~/leo-stt/.venv/bin/python",
            "wsl_work": "~/leo-stt/runs", "runs_dir": "data/stt/runs", "models_dir": "models/asr",
            "epochs": 8, "batch": 4, "lr": 5e-4, "adapter_dim": 32, "min_free_gb": 4.5}


def setting(config, key: str):
    return config.get("stt", key, default=DEFAULTS[key])


# -- your takes -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Take:
    wav: Path
    text: str
    speech_secs: float

    @property
    def name(self) -> str:
        return f"{self.wav.parent.name}/{self.wav.name}"


def takes(root: Path, keep: Callable[[Path], bool] = lambda _wav: True) -> list[Take]:
    """Every take in a folder of sessions (that ``keep`` allows), with its text."""
    out = []
    for folder in sessions(root):
        for wav in sorted(folder.glob("clip-*.wav")):
            if not keep(wav):
                continue
            txt = wav.with_suffix(".txt")
            text = txt.read_text(encoding="utf-8").strip() if txt.exists() else ""
            if text:
                out.append(Take(wav, text, _speech_secs(clip_meta(wav))))
    return out


def _bucket(take: Take) -> float:
    """Where a take's name hashes to in [0, 1): the same on every run."""
    return int(hashlib.sha1(take.name.encode("utf-8")).hexdigest()[:8], 16) / 2**32


def split(items: list[Take]) -> tuple[list[Take], list[Take]]:
    """(train, held back). A take is held back when its name hashes below ``VAL_SHARE``, so it
    stays on its side however many takes are added later (only a small set, with fewer than
    ``MIN_VAL`` such takes, is topped up with the next-lowest)."""
    if len(items) < 2 * MIN_VAL:
        raise ValueError(f"only {len(items)} takes: at least {2 * MIN_VAL} are needed")
    ranked = sorted(items, key=_bucket)
    held = {t.wav for t in ranked if _bucket(t) < VAL_SHARE} | {t.wav for t in ranked[:MIN_VAL]}
    return [t for t in items if t.wav not in held], [t for t in items if t.wav in held]


def to_wsl(path: Path) -> str:
    """A Windows path as WSL sees it (G:\\x\\y -> /mnt/g/x/y)."""
    p = Path(path).resolve()
    if len(p.drive) != 2 or p.drive[1] != ":":
        raise ValueError(f"{p} isn't on a drive letter WSL can see")
    return "/mnt/" + p.drive[0].lower() + "/" + "/".join(p.parts[1:])


def write_manifest(path: Path, items: list[Take]) -> None:
    """NeMo's manifest: one JSON line per take (audio path as WSL sees it, length, text)."""
    import soundfile

    with path.open("w", encoding="utf-8", newline="\n") as f:
        for t in items:
            f.write(json.dumps({"audio_filepath": to_wsl(t.wav),
                                "duration": round(soundfile.info(str(t.wav)).duration, 3),
                                "text": t.text}) + "\n")


# -- the GPU ----------------------------------------------------------------------------------

def free_gpu(config) -> list[str]:
    """Unload what Ollama holds (Nandi's chat model), so training gets the GPU. Returns what
    was unloaded; nothing if Ollama isn't running."""
    from ..models.ollama_backend import OllamaBackend

    o = lambda key, default: config.get("models", "ollama", key, default=default)  # noqa: E731
    backend = OllamaBackend(str(o("host", "http://localhost:11434")), str(o("model", "")))
    if not backend.available():
        return []
    return backend.unload_all()


# -- training in WSL --------------------------------------------------------------------------

def _home(path: str) -> str:
    """A WSL path for bash, with ``~/`` as the user's home."""
    return '"$HOME"/' + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


def wsl_command(config, run: str, train_manifest: Path, val_manifest: Path, out: Path,
                epochs: int, batch: int) -> list[str]:
    work = _home(f"{str(setting(config, 'wsl_work')).rstrip('/')}/{run}")
    args = ["--train", to_wsl(train_manifest), "--val", to_wsl(val_manifest),
            "--out", to_wsl(out), "--epochs", str(epochs), "--batch", str(batch),
            "--lr", str(setting(config, "lr")), "--adapter-dim", str(setting(config, "adapter_dim")),
            "--min-free-gb", str(setting(config, "min_free_gb"))]
    script = (f"mkdir -p {work} && HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1 exec "
              f"{_home(str(setting(config, 'wsl_python')))} {shlex.quote(to_wsl(SCRIPT))} "
              f"--work {work} {shlex.join(args)} 2>&1")
    return ["wsl.exe", "-d", str(setting(config, "wsl_distro")), "--exec", "bash", "-c", script]


def _pkill_pattern(cmd: list[str]) -> str:
    """Narrow pkill target to this run's work directory when available."""
    import re

    script = cmd[6] if len(cmd) > 6 else ""
    m = re.search(r"--work\s+\S+/([A-Za-z0-9._-]+)", script)
    return f"train_adapter.py.*{m.group(1)}" if m else "train_adapter.py"


def run_wsl(cmd: list[str], log_path: Path, on_event: Callable[[dict], None],
            popen=subprocess.Popen) -> int:
    """Run the training, writing everything it prints to ``log_path`` and handing each event
    line to ``on_event``. Returns its exit code. Ctrl+C stops it inside WSL too."""
    with log_path.open("a", encoding="utf-8") as logf:
        logf.write(f"$ {subprocess.list2cmdline(cmd)}\n")
        proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                     encoding="utf-8", errors="replace")
        try:
            for line in proc.stdout:
                logf.write(line)
                if line.startswith(MARK):
                    try:
                        on_event(json.loads(line[len(MARK):]))
                    except ValueError:
                        log.warning("bad event line from training", extra={"line": line[:200]})
            return proc.wait()
        except KeyboardInterrupt:
            if hasattr(proc, "terminate"):
                proc.terminate()
            if len(cmd) >= 3:
                subprocess.run([*cmd[:3], "--exec", "pkill", "-f", _pkill_pattern(cmd)],
                               capture_output=True, timeout=30)
            raise
        except Exception:
            if hasattr(proc, "terminate"):
                proc.terminate()
            raise
        finally:
            if hasattr(proc, "poll") and proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    if hasattr(proc, "kill"):
                        proc.kill()


def describe(event: dict) -> str | None:
    """An event from the training, in words (None: nothing to show)."""
    e = event.get("event")
    pct = lambda v: "?" if v is None else f"{100 * v:.1f}%"  # noqa: E731
    if e == "gpu":
        return f"  GPU: {event['name']}, {event['free_gb']} of {event['total_gb']} GB free"
    if e == "model":
        return (f"  Training {event['trainable'] / 1e6:.1f}M of the model's "
                f"{event['total'] / 1e6:.0f}M weights (an adapter; the rest stays as it is)")
    if e == "stock":
        return f"  Before training: {pct(event['val_wer'])} of words wrong on the held-back takes"
    if e == "epoch":
        return (f"  Epoch {event['epoch']}/{event['epochs']}: {pct(event['val_wer'])} wrong on "
                f"held-back takes  ({event['secs']:.0f} s, {event['peak_gb']} GB)")
    if e == "best":
        return f"  Best epoch: {pct(event['val_wer'])} wrong on held-back takes"
    if e == "exporting":
        return "  Converting it for Nandi (int8 ONNX)..."
    if e == "exported":
        size = sum(event.get("mb", {}).values())
        line = f"  Converted for Nandi (int8, {size:.0f} MB)"
        if event.get("int8_rel_diff", 0) > INT8_DIFF_WARN:
            line += (f"; its encoder is unusually far from PyTorch's ({100 * event['int8_rel_diff']:.0f}%"
                     " apart), so the conversion may be broken: the scores will show")
        return line
    if e == "error":
        return f"  Training failed: {event['message']}"
    return None


# -- judging ----------------------------------------------------------------------------------

def score(config, model: Path | str):
    """Your test set through ``model`` (a sherpa model folder), scored by Nandi's own code."""
    from ..config import Config, _deep_merge
    from ..improve.bench import BenchResult, run_stt

    cfg = Config(_deep_merge(config.data, {"voice": {"stt": {"model": str(model)}}}), root=config.root)
    result = BenchResult()
    run_stt(cfg, result)
    return result


JUDGED = ("stt.wer", "stt.wake_pct")   # what makes a tuned recogniser better or worse


def clearly_better(before, after) -> bool:
    """Fewer words wrong, or "Hey Nandi" heard well enough to wake more often, by more than
    the benchmark's noise margin, and neither worse by more than it."""
    from ..improve.bench import compare

    verdict = compare(before, after)
    return (any(ch.metric in JUDGED for ch in verdict.improvements)
            and not any(ch.metric in JUDGED for ch in verdict.regressions))


def report(before, after) -> list[str]:
    pct = lambda r, k="stt.wer": f"{100 * r.metrics[k]:5.1f}%" if k in r.metrics else "    -"  # noqa: E731
    lines = [f"  {'':36} {'now':>7} {'tuned':>7}",
             f"  {'all of your test set':36} {pct(before):>7} {pct(after):>7}"]
    kinds_b, kinds_a = before.details.get("stt_kinds", {}), after.details.get("stt_kinds", {})
    from .prompts import KINDS

    for kind in sorted(set(kinds_b) | set(kinds_a)):
        b, a = kinds_b.get(kind, {}).get("wer"), kinds_a.get(kind, {}).get("wer")
        fmt = lambda v: "-" if v is None else f"{100 * v:.1f}%"  # noqa: E731
        lines.append(f"    {KINDS.get(kind, kind):34} {fmt(b):>7} {fmt(a):>7}")
    if "stt.wake_pct" in before.metrics or "stt.wake_pct" in after.metrics:
        woke = lambda r: f"{r.metrics['stt.wake_pct']:.0f}%" if "stt.wake_pct" in r.metrics else "-"  # noqa: E731
        lines.append(f"  {'Hey Nandi takes that would wake it':36} {woke(before):>7} {woke(after):>7}")
    return lines


# -- the command ------------------------------------------------------------------------------

def train(config, *, dry_run: bool = False, source: str | None = None, epochs: int | None = None,
          batch: int | None = None, trial: bool = True, run=run_wsl, out=print) -> int:
    """``nandi stt train``. ``run`` (the WSL training) is for tests."""
    from ..improve.adopt import other_runtimes

    if source and not dry_run:
        out("--from is only for a dry run: a real tuning uses your training set ([stt] train_dir).")
        return 2
    engine = str(config.get("voice", "stt", "engine", default="sherpa-offline")).lower()
    if not dry_run and engine != "sherpa-offline":
        out(f"Can't tune [voice.stt] engine = {engine!r}: `nandi stt train` tunes Parakeet "
            "(sherpa-offline). Switch [voice.stt] engine to \"sherpa-offline\" or use --dry-run.")
        return 1
    root = config.resolve_path(source) if source else train_dir(config)
    items = takes(root)
    minutes = sum(t.speech_secs for t in items) / 60
    out(f"Training takes in {root}: {len(items)}, {minutes:.1f} minutes of speech.")
    if not source:
        turns = takes(conversations_dir(config), keep=for_training)
        if turns:
            items += turns
            out(f"Reviewed conversation turns: {len(turns)}, "
                f"{sum(t.speech_secs for t in turns) / 60:.1f} minutes of speech.")
        calls = takes(wake.wake_dir(config), keep=wake.for_training)
        if calls:
            items += calls
            out(f"Hey Nandi takes: {len(calls)}, "
                f"{sum(t.speech_secs for t in calls) / 60:.1f} minutes of speech.")
        minutes = sum(t.speech_secs for t in items) / 60
    if not dry_run and minutes < TRAIN_GOALS[0]:
        out(f"That's not enough yet: about {TRAIN_GOALS[0]} minutes are needed to tune it "
            f"(more with: nandi stt record --train).")
        return 1
    try:
        train_set, val_set = split(items)
    except ValueError as exc:
        out(f"Can't train: {exc}.")
        return 1
    others = other_runtimes(config)
    if others:
        out(f"Nandi is running (process {', '.join(map(str, others))}). Stop it first: it would "
            "load its chat model back onto the GPU in the middle of training.")
        return 1
    out("Scoring your test set with the model Nandi uses now...")
    test = score(config, config.get("voice", "stt", "model", default=""))
    if "stt.wer" not in test.metrics:
        out(f"Can't judge a tuned model without your test set: "
            f"{test.skipped.get('stt', 'it scored nothing')}.")
        return 1

    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_dir = config.resolve_path(str(setting(config, "runs_dir"))) / stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    model_dir = config.resolve_path(str(setting(config, "models_dir"))) / f"{MODEL_PREFIX}{stamp}"
    record = {"run": stamp, "dry_run": dry_run, "source": str(root), "takes": len(items),
              "minutes": round(minutes, 2), "train": [t.name for t in train_set],
              "held_back": [t.name for t in val_set], "model": str(model_dir), "events": []}
    write_manifest(run_dir / "train.jsonl", train_set)
    write_manifest(run_dir / "val.jsonl", val_set)

    def save(**fields) -> None:
        record.update(fields)
        (run_dir / "result.json").write_text(json.dumps(record, indent=1), encoding="utf-8")

    unloaded = free_gpu(config)
    if unloaded:
        out(f"Unloaded {', '.join(unloaded)} from the GPU (it loads again when Nandi next needs it).")
    epochs = int(epochs or setting(config, "epochs"))
    batch = int(batch or setting(config, "batch"))
    out(f"Training on {len(train_set)} takes, {len(val_set)} held back, {epochs} epochs, in WSL. "
        f"The first minute or so is loading the model.")

    def on_event(event: dict) -> None:
        record["events"].append(event)
        line = describe(event)
        if line:
            out(line)

    try:
        rc = run(wsl_command(config, stamp, run_dir / "train.jsonl", run_dir / "val.jsonl",
                             model_dir, epochs, batch), run_dir / "train.log", on_event)
    except KeyboardInterrupt:
        shutil.rmtree(model_dir, ignore_errors=True)
        save(outcome="stopped")
        out("\nStopped; nothing changed.")
        return 1
    except OSError as exc:                             # wsl.exe missing
        shutil.rmtree(model_dir, ignore_errors=True)
        save(outcome="error", error=str(exc))
        out(f"Couldn't start WSL: {exc}")
        return 1
    if rc != 0 or not any(e.get("event") == "done" for e in record["events"]):
        shutil.rmtree(model_dir, ignore_errors=True)
        save(outcome="error", exit_code=rc)
        out(f"Training didn't finish (exit {rc}). The full log: {run_dir / 'train.log'}")
        return 1

    out("Scoring your test set with the tuned model...")
    tuned = score(config, model_dir)
    for line in report(test, tuned):
        out(line)
    save(before=test.as_dict(), after=tuned.as_dict())
    better = "stt.wer" in tuned.metrics and clearly_better(test, tuned)
    if dry_run:
        shutil.rmtree(model_dir, ignore_errors=True)
        save(outcome="dry run")
        out(f"Dry run: {'it would go on to a trial' if better else 'not clearly better'}; the "
            f"model is deleted and Nandi is unchanged. Record: {run_dir}")
        return 0
    if not better:
        shutil.rmtree(model_dir, ignore_errors=True)
        save(outcome="not better")
        out("Not clearly better than the model Nandi uses now, so it was deleted. More training "
            "speech usually helps: nandi stt record --train")
        return 0
    return _adopt(config, model_dir, test, tuned, len(items), minutes, trial, save, out)


def _adopt(config, model_dir: Path, before, after, count: int, minutes: float, trial: bool,
           save, out) -> int:
    from ..improve.candidates import setting_candidate
    from ..improve.cycle import Busy, improve_enabled, try_now

    value = model_dir.relative_to(config.root).as_posix() if model_dir.is_relative_to(config.root) \
        else str(model_dir)
    title = (f"speech recogniser tuned to your voice ({count} takes, {minutes:.0f} min): "
             f"{100 * before.metrics['stt.wer']:.1f}% -> {100 * after.metrics['stt.wer']:.1f}% "
             "of words wrong on your test set"
             + (f", Hey Nandi heard well enough to wake {before.metrics['stt.wake_pct']:.0f}% -> "
                f"{after.metrics['stt.wake_pct']:.0f}%"
                if "stt.wake_pct" in before.metrics and "stt.wake_pct" in after.metrics else ""))
    candidate = setting_candidate(config, "voice.stt.model", value, "stt-train", title)
    if not improve_enabled(config) or not trial:
        save(outcome="better", candidate=None)
        out(f"Clearly better. To use it, set in config/nandi.local.toml:\n  [voice.stt]\n"
            f"  model = \"{value}\"")
        return 0
    out("Clearly better. Trying it the way self-improvement tries any change: the whole "
        "benchmark with and without it (10 minutes or more)...")
    try:
        stored, result = try_now(config, candidate)
    except Busy:
        save(outcome="better", candidate=None)
        out("Another Nandi process is running a self-improvement cycle; run this again later, or "
            f"set [voice.stt] model = \"{value}\" yourself.")
        return 1
    decision = result.decision if result else "error"
    save(outcome=decision, candidate=stored.id, reason=result.reason if result else "")
    out(f"#{stored.id}: {decision}, {result.reason if result else 'the trial did not run'}")
    if decision == "reject":
        shutil.rmtree(model_dir, ignore_errors=True)
        out("The tuned model was deleted.")
    elif decision == "adopt":
        out("It switches over when Nandi isn't running: at its next start, or now with: "
            "python -m nandi improve switchover. If real use gets worse during probation, it's "
            "undone by itself (or: python -m nandi improve rollback " + str(stored.id) + ").")
    elif decision == "propose":
        out(f"It needs your OK: python -m nandi improve adopt {stored.id}")
    return 0 if decision in ("adopt", "propose") else 1
