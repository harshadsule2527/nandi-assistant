"""``nandi bench``: measures how good and how fast Nandi is, so a change can be judged by numbers.

Suites (each one runs only when what it needs is there; otherwise it is skipped, with why):

* **tools**: the tool-calling eval (``evals/tool_calls.jsonl``) plus your own reviewed cases
  (``[bench] own_cases``, from ``nandi improve cases``) through a sandboxed orchestrator, so
  nothing is executed. Quality: pass rate; speed: median model-route seconds.
* **reply**: a few everyday chat prompts through the same orchestrator. Speed: time to the
  first words and to the full reply.
* **stt**: your recorded clips (``nandi stt record``) through Whisper as configured. Quality:
  word error rate; speed: processing time per second of audio.
* **wake**: your clips and other people's (``<bench dir>/others``) scored against your voice
  profile. Quality: your lowest score, and the gap to the highest other voice.
* **memory**: a fixed set of facts and questions through the configured embedder. Quality:
  how many questions find their fact.

The model is asked with temperature 0, so two runs of the same Nandi agree, and a change in
the numbers comes from the change being tried.
"""

from __future__ import annotations

import functools
import json
import re
import statistics
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..logging_setup import get_logger

log = get_logger("nandi.improve.bench")

SUITES = ("tools", "reply", "stt", "wake", "memory")
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm"}


@dataclass(frozen=True)
class Metric:
    label: str
    better: str            # "higher" | "lower"
    kind: str              # "quality" | "speed"
    tol_abs: float = 0.0   # a difference within tolerance is noise
    tol_rel: float = 0.0   # relative tolerance (of the baseline value); the larger one wins


METRICS: dict[str, Metric] = {
    "tools.pass_pct": Metric("tool calls right (%)", "higher", "quality", tol_abs=2.5),
    "own.pass_pct": Metric("your own cases right (%)", "higher", "quality", tol_abs=0.5),
    "tools.model_median_s": Metric("tool decision time (s)", "lower", "speed", 0.15, 0.20),
    "reply.first_ms": Metric("time to first words (ms)", "lower", "speed", 60, 0.20),
    "reply.total_ms": Metric("time to full reply (ms)", "lower", "speed", 150, 0.20),
    "stt.wer": Metric("speech-to-text word errors", "lower", "quality", tol_abs=0.02),
    # One take more or less in a small set of wake takes is noise (each is several percent).
    "stt.wake_pct": Metric("\"Hey Nandi\" heard well enough to wake (%)", "higher", "quality",
                           tol_abs=10.0),
    "stt.ms_per_s": Metric("speech-to-text time per audio second (ms)", "lower", "speed", 20, 0.20),
    "wake.owner_min": Metric("your lowest voice score", "higher", "quality", tol_abs=0.03),
    "wake.margin": Metric("gap between you and other voices", "higher", "quality", tol_abs=0.03),
    "memory.recall_pct": Metric("memory questions answered (%)", "higher", "quality", tol_abs=0.5),
}

REPLY_PROMPTS = [
    "Tell me a fun fact about the moon.",
    "What's a good way to start the morning?",
    "Give me one tip for staying focused.",
    "How do I boil an egg?",
    "Suggest a name for a black cat.",
]

# (fact to remember, question that should find it)
MEMORY_PAIRS = [
    ("My sister's birthday is on June 3rd.", "When is my sister's birthday?"),
    ("I park my car on level 2 of the office garage.", "Where did I leave the car?"),
    ("My favourite food is paneer butter masala.", "What dish do I like most?"),
    ("The wifi password at home is written on the fridge.", "Where can I find the wifi password?"),
    ("I am allergic to peanuts.", "Do I have any food allergies?"),
    ("My dentist is Dr. Mehta in Baner.", "Who is my dentist?"),
    ("I usually go to the gym at 7 am on weekdays.", "When do I work out?"),
    ("My laptop is a Lenovo Legion with an RTX 3060.", "What computer do I have?"),
    ("Rent is due on the 5th of every month.", "When do I pay rent?"),
    ("My manager's name is Priya.", "Who is my boss?"),
]


@dataclass
class BenchResult:
    metrics: dict[str, float] = field(default_factory=dict)
    samples: dict[str, int] = field(default_factory=dict)       # how many items each metric is over
    skipped: dict[str, str] = field(default_factory=dict)       # suite -> why
    details: dict = field(default_factory=dict)
    info: dict = field(default_factory=dict)                    # model, settings measured
    ts: float = field(default_factory=time.time)
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "BenchResult":
        known = {k: data[k] for k in ("metrics", "samples", "skipped", "details", "info", "ts",
                                      "seconds") if k in data}
        return cls(**known)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.as_dict(), indent=2, default=str), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "BenchResult":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


# -- comparing ---------------------------------------------------------------------------


@dataclass
class Change:
    metric: str
    before: float
    after: float

    def text(self) -> str:
        m = METRICS.get(self.metric)
        label = m.label if m else self.metric
        return f"{label}: {_fmt(self.before)} -> {_fmt(self.after)}"


@dataclass
class Verdict:
    regressions: list[Change] = field(default_factory=list)
    improvements: list[Change] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)    # measured before, not after (it broke)
    same: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.regressions and not self.missing

    def improved(self, kind: str | None = None) -> bool:
        return any(kind is None or METRICS[c.metric].kind == kind for c in self.improvements
                   if c.metric in METRICS)

    def as_dict(self) -> dict:
        return {"regressions": [asdict(c) for c in self.regressions],
                "improvements": [asdict(c) for c in self.improvements],
                "missing": self.missing, "same": self.same}

    @classmethod
    def from_dict(cls, data: dict) -> "Verdict":
        return cls([Change(**c) for c in data.get("regressions", [])],
                   [Change(**c) for c in data.get("improvements", [])],
                   list(data.get("missing", [])), list(data.get("same", [])))

    def lines(self) -> list[str]:
        out = [f"worse: {c.text()}" for c in self.regressions]
        out += [f"broken: {METRICS[m].label if m in METRICS else m} could not be measured"
                for m in self.missing]
        out += [f"better: {c.text()}" for c in self.improvements]
        return out


def _fmt(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 10 else f"{v:.0f}"


def compare(before: BenchResult, after: BenchResult) -> Verdict:
    """Which metrics got worse or better beyond their noise tolerance."""
    v = Verdict()
    for name, b in before.metrics.items():
        m = METRICS.get(name)
        if m is None:
            continue
        if name not in after.metrics:
            v.missing.append(name)
            continue
        a = after.metrics[name]
        tol = max(m.tol_abs, m.tol_rel * abs(b))
        gain = (a - b) if m.better == "higher" else (b - a)
        if gain < -tol:
            v.regressions.append(Change(name, b, a))
        elif gain > tol:
            v.improvements.append(Change(name, b, a))
        else:
            v.same.append(name)
    return v


# -- the suites ---------------------------------------------------------------------------


def bench_dir(config) -> Path:
    return config.resolve_path(config.get("bench", "dir", default="data/bench"))


def own_cases_path(config) -> Path:
    return config.resolve_path(config.get("bench", "own_cases", default="data/evals/own_cases.jsonl"))


def _code_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _backend(config):
    from ..models.ollama_backend import OllamaBackend

    o = config.get("models", "ollama", default={})
    return OllamaBackend(host=o.get("host", "http://localhost:11434"),
                         model=o.get("model", "qwen2.5:7b-instruct"),
                         keep_alive=o.get("keep_alive", "30m"), temperature=0.0,
                         num_predict=int(o.get("num_predict", 0) or 0), think=o.get("think", None),
                         num_ctx=int(o.get("num_ctx", 0) or 0), num_gpu=int(o.get("num_gpu", 0) or 0))


def _close_orchestrator(orch) -> None:
    orch.memory.close()
    for tool in orch.registry.tools:
        for attr in ("store", "ltm"):
            handle = getattr(tool, attr, None)
            if handle is not None:
                try:
                    handle.close()
                except Exception:  # noqa: BLE001 - shared handles close once
                    pass


def _deterministic(config):
    """The same config with the model asked at temperature 0 (repeatable measurements)."""
    from ..config import Config, _deep_merge

    data = _deep_merge(config.data, {"agent": {"temperature": 0.0},
                                     "models": {"ollama": {"temperature": 0.0}}})
    return Config(data, config.root)


def run_model_suites(config, result: BenchResult, suites: set[str], progress=None) -> None:
    """tools + reply: one sandboxed orchestrator over the configured model."""
    from ..evals.tool_calls import load_cases, run_eval, sandbox_orchestrator

    backend = _backend(config)
    if not backend.available():
        for s in suites & {"tools", "reply"}:
            result.skipped[s] = f"Ollama isn't reachable at {backend.host}"
        return
    if not backend.has_model(backend.model):
        for s in suites & {"tools", "reply"}:
            result.skipped[s] = f"model {backend.model} isn't pulled"
        return
    result.info["model"] = backend.model
    cfg = _deterministic(config)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        orch = sandbox_orchestrator(cfg, backend, Path(tmp))
        try:
            orch.warmup()
            if "tools" in suites:
                cases = load_cases(_code_root() / "evals" / "tool_calls.jsonl")
                own_path = own_cases_path(config)
                own = load_cases(own_path) if own_path.exists() else []
                for c in own:
                    c["category"] = "own"
                report = run_eval(orch, cases + own, model=backend.model, progress=progress)
                s = report.summary()
                general = [r for r in report.results if r.category != "own"]
                result.metrics["tools.pass_pct"] = round(
                    100.0 * sum(r.ok for r in general) / len(general), 2) if general else 0.0
                result.samples["tools.pass_pct"] = len(general)
                if s["model_cases"]:
                    result.metrics["tools.model_median_s"] = s["model_median_secs"]
                    result.samples["tools.model_median_s"] = s["model_cases"]
                mine = [r for r in report.results if r.category == "own"]
                if mine:
                    result.metrics["own.pass_pct"] = round(100.0 * sum(r.ok for r in mine) / len(mine), 2)
                    result.samples["own.pass_pct"] = len(mine)
                result.details["tools_failed"] = [r.id for r in report.results if not r.ok]
            if "reply" in suites:
                firsts, totals = [], []
                for i, prompt in enumerate(REPLY_PROMPTS):
                    start = time.perf_counter()
                    first = None
                    for chunk in orch.handle_stream(prompt, session=f"bench-{i}"):
                        if first is None and chunk.strip():
                            first = time.perf_counter()
                    end = time.perf_counter()
                    firsts.append(((first or end) - start) * 1000)
                    totals.append((end - start) * 1000)
                    if progress is not None:
                        progress(None)
                result.metrics["reply.first_ms"] = round(statistics.median(firsts), 1)
                result.metrics["reply.total_ms"] = round(statistics.median(totals), 1)
                result.samples["reply.first_ms"] = result.samples["reply.total_ms"] = len(firsts)
        finally:
            _close_orchestrator(orch)


def speech_clips(directory: Path) -> list[tuple[Path, str]]:
    """(audio, reference text) pairs: ``<name>.wav`` next to ``<name>.txt``, in the folder and
    in its session folders (``nandi stt record`` saves one per session)."""
    if not directory.is_dir():
        return []
    files = [p for p in directory.iterdir() if p.is_file()]
    files += [p for d in sorted(directory.iterdir()) if d.is_dir() for p in d.iterdir()]
    out = []
    for audio in sorted(files):
        ref = audio.with_suffix(".txt")
        if audio.suffix.lower() in AUDIO_EXT and ref.exists():
            out.append((audio, ref.read_text(encoding="utf-8").strip()))
    return out


def clip_kind(audio: Path) -> str:
    """The kind of speech a clip is (``nandi stt record`` notes it), else "older clips"."""
    try:
        return json.loads(audio.with_suffix(".json").read_text(encoding="utf-8"))["kind"]
    except (OSError, ValueError, KeyError, TypeError):
        return "older clips"


def other_clips(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.suffix.lower() in AUDIO_EXT)


def _load_audio(path: Path, rate: int = 16000):
    """16 kHz mono float32. libsndfile (soundfile) reads WAV, FLAC, OGG and MP3; PyAV
    (FFmpeg) reads the rest (M4A, WebM). Not faster-whisper's ``decode_audio``: it
    passes PyAV an option that PyAV 19 removed, so every clip failed to load."""
    import numpy as np
    import soundfile as sf
    import soxr

    try:
        audio, source_rate = sf.read(str(path), dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
    except sf.LibsndfileError:
        import av

        resampler = av.AudioResampler(format="flt", layout="mono", rate=rate)
        chunks = []
        with av.open(str(path)) as container:
            for frame in container.decode(audio=0):
                chunks += [f.to_ndarray().reshape(-1) for f in resampler.resample(frame)]
            chunks += [f.to_ndarray().reshape(-1) for f in resampler.resample(None)]
        audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        source_rate = rate
    if source_rate != rate:
        audio = soxr.resample(audio, source_rate, rate)
    return np.ascontiguousarray(audio, dtype=np.float32)


@functools.cache
def _normalizer():
    """OpenAI's English text normaliser (the one the Open ASR Leaderboard scores with), so
    "four" and "4", "I'll" and "I will", "uh" and nothing count as the same."""
    try:
        from whisper_normalizer.english import EnglishTextNormalizer
    except ImportError:
        return None
    return EnglishTextNormalizer()


def normalize_text(text: str) -> str:
    normalizer = _normalizer()
    if normalizer is not None:
        return re.sub(r"\s+", " ", normalizer(text)).strip()
    text = re.sub(r"[^\w\s']", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def _app_names(config, cfg):
    """Nandi's app names, for the recogniser's hotwords as in voice (``hotwords_apps``)."""
    if not cfg.hotwords_apps or cfg.engine == "whisper":
        return None
    from ..tools.app_index import AppIndex
    from ..tools.permissions import load_permissions

    perms = load_permissions(config)
    return AppIndex(aliases=perms.allowed_apps(), deny=perms.denied_apps(),
                    background=False).spoken_names


def run_stt(config, result: BenchResult) -> None:
    """Word errors and speed of the speech recogniser ``[voice.stt]`` configures (the same
    code the voice pipeline runs, see ``voice/asr.py``), on your recorded clips, plus the
    test-side shares of your reviewed conversation turns (``stt/turns.py``) and of your
    "Hey Nandi" takes (``stt/wake.py``). For those, also ``stt.wake_pct``: how many it heard
    well enough to wake Nandi."""
    from ..stt import wake
    from ..stt.turns import test_clips

    wake_clips = wake.test_clips(config)
    clips = speech_clips(bench_dir(config) / "speech") + test_clips(config) + wake_clips
    if not clips:
        result.skipped["stt"] = "no recorded clips yet (record some with: nandi stt record)"
        return
    try:
        import jiwer

        from ..voice.asr import ASRConfig, make_recognizer
        cfg = ASRConfig.from_config(config)
        recognizer = make_recognizer(cfg, extra_hotwords=_app_names(config, cfg))
    except ImportError as exc:
        result.skipped["stt"] = f"missing package: {exc.name}"
        return
    refs, hyps, heard, audio_secs, spent = [], [], [], 0.0, 0.0
    from ..voice.asr import LanguageGuard
    from ..voice.hindi_recovery import Clarification, ctc_path
    from ..voice.mixed_speech import MixedSpeech, apply_names, model_path, needs_number_check, verifier_path
    from ..voice.transcript_filter import phantom_reason
    wake_paths = {p for p, _ in wake_clips}
    guard = mixed = None
    names = config.get("voice", "stt", "hinglish_names", default={})
    retry = config.get("voice", "stt", "wake_retry", default=True)
    if (cfg.engine == "sherpa-offline" and cfg.language == "en" and hasattr(recognizer, "transcribe_scored")
            and config.get("voice", "stt", "language_guard", default=True)):
        guard = LanguageGuard(config.resolve_path("models/whisper/tiny"), wake.wake_phrases(config))
        if config.get("voice", "stt", "hinglish", default=True):
            mixed = MixedSpeech(model_path(config), cfg.threads, verifier_path(config), names, ctc_path(config))
    recovered = clarified = mixed_turns = 0
    for path, ref in clips:
        audio = _load_audio(path)
        start = time.perf_counter()
        if guard and retry and path in wake_paths:
            text, confidence = recognizer.transcribe_scored(audio)
            try:
                alternate = guard.recover_wake(recognizer, audio, text, confidence)
            except ImportError:
                result.skipped["wake_retry"] = "scipy not installed"
                alternate = ""
            if alternate:
                recovered += 1
                text = alternate
        elif guard and path not in wake_paths:
            # Simulate an addressed segment. A request for repetition has no transcript.
            pcm = (audio * 32768).round().clip(-32768, 32767).astype("int16").tobytes()
            text, confidence = recognizer.transcribe_scored(pcm)
            if phantom_reason(text):
                text = ""
            elif guard.uncertain(text, confidence, pcm) or (mixed and needs_number_check(text)):
                repair = mixed and needs_number_check(text)
                alternate = mixed.transcribe(pcm, text) if mixed else ""
                if isinstance(alternate, Clarification):
                    alternate = ""
                mixed_turns += int(bool(alternate))
                clarified += int(not alternate)
                text = alternate or (text if repair else "")
            if mixed and names:
                text = apply_names(text, names)
        else:
            text = recognizer.transcribe(audio)
        spent += time.perf_counter() - start
        audio_secs += len(audio) / 16000
        refs.append(normalize_text(ref))
        hyps.append(normalize_text(text))
        heard.append(text)
    result.info["stt_model"] = cfg.model if cfg.engine == "whisper" else f"{cfg.engine}:{Path(cfg.model).name}"
    result.metrics["stt.wer"] = round(float(jiwer.wer(refs, hyps)), 4)
    result.metrics["stt.ms_per_s"] = round(1000 * spent / max(audio_secs, 1e-6), 1)
    result.samples["stt.wer"] = result.samples["stt.ms_per_s"] = len(clips)
    if guard:
        result.info.update(stt_clarified=clarified, stt_mixed=mixed_turns)
    if wake_clips:
        result.info["wake_recovered"] = recovered
        phrases = wake.wake_phrases(config)
        # As heard, not normalised: the live wake check sees the recogniser's own text.
        woke = sum(wake.wakes(h, phrases) for h in heard[len(clips) - len(wake_clips):])
        result.metrics["stt.wake_pct"] = round(100 * woke / len(wake_clips), 1)
        result.samples["stt.wake_pct"] = len(wake_clips)
    result.details["stt"] = [{"clip": f"{p.parent.name}/{p.name}", "heard": h}
                             for (p, _), h in zip(clips, hyps)]
    kinds: dict[str, tuple[list, list]] = {}
    for (path, _), ref, hyp in zip(clips, refs, hyps):
        kinds.setdefault(clip_kind(path), ([], []))
        kinds[clip_kind(path)][0].append(ref)
        kinds[clip_kind(path)][1].append(hyp)
    result.details["stt_kinds"] = {k: {"wer": round(float(jiwer.wer(r, h)), 4), "clips": len(r)}
                                   for k, (r, h) in sorted(kinds.items())}


def run_wake(config, result: BenchResult) -> None:
    from ..voice.speaker import (MODEL_DIR, SpeakerVerifier, VoiceProfile, ensure_model,
                                 profile_path, voice_id_available)

    owner = [p for p, _ in speech_clips(bench_dir(config) / "speech")]
    if not owner:
        result.skipped["wake"] = "no recorded clips of your voice yet (nandi stt record)"
        return
    if not voice_id_available():
        result.skipped["wake"] = "sherpa-onnx isn't installed"
        return
    profile = VoiceProfile.load(profile_path(config))
    if profile is None:
        result.skipped["wake"] = "no voice profile (nandi voice-enroll)"
        return
    model_dir = config.resolve_path(config.get("bench", "speaker_model_dir", default=MODEL_DIR))
    verifier = SpeakerVerifier(ensure_model(model_dir))
    verifier.use_profile(profile)
    mine = [verifier.score(_load_audio(p)) for p in owner]
    result.metrics["wake.owner_min"] = round(min(mine), 4)
    result.samples["wake.owner_min"] = len(mine)
    others = [verifier.score(_load_audio(p)) for p in other_clips(bench_dir(config) / "others")]
    if others:
        result.metrics["wake.margin"] = round(min(mine) - max(others), 4)
        result.samples["wake.margin"] = len(others)
    result.details["wake"] = {"owner": [round(s, 3) for s in mine],
                              "others": [round(s, 3) for s in others]}


def run_memory(config, result: BenchResult) -> None:
    from ..memory import LongTermMemory, build_embedder

    embedder = build_embedder(config)
    result.info["embedder"] = type(embedder).__name__
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        ltm = LongTermMemory(Path(tmp) / "bench.db", embedder)
        try:
            ids = [ltm.add(fact) for fact, _ in MEMORY_PAIRS]
            found = 0
            for want, (_, question) in zip(ids, MEMORY_PAIRS):
                hits = ltm.search(question, k=1)   # the embedder's own relevance floor, as live
                found += bool(hits) and hits[0].id == want
        finally:
            ltm.close()
    result.metrics["memory.recall_pct"] = round(100.0 * found / len(MEMORY_PAIRS), 2)
    result.samples["memory.recall_pct"] = len(MEMORY_PAIRS)


def run_bench(config, suites: list[str] | None = None, progress=None) -> BenchResult:
    """Run the suites (all by default). A suite that fails is recorded as skipped, so its
    metrics are missing and a comparison with a run that had them counts as broken."""
    wanted = set(suites or SUITES)
    result = BenchResult()
    start = time.perf_counter()
    steps = [("tools", lambda: run_model_suites(config, result, wanted & {"tools", "reply"}, progress)),
             ("stt", lambda: run_stt(config, result)),
             ("wake", lambda: run_wake(config, result)),
             ("memory", lambda: run_memory(config, result))]
    for name, step in steps:
        group = {"tools", "reply"} if name == "tools" else {name}
        if not wanted & group:
            continue
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - one suite failing must not lose the others
            log.exception("bench suite %s failed", name)
            for s in wanted & group:
                result.skipped[s] = f"failed: {exc}"
    result.seconds = round(time.perf_counter() - start, 1)
    return result


# -- printing -------------------------------------------------------------------------------


def format_result(result: BenchResult) -> str:
    lines = [f"Benchmark ({result.seconds:.0f} s)" + (f", model {result.info['model']}"
                                                     if result.info.get("model") else "")]
    for name, m in METRICS.items():
        if name in result.metrics:
            n = result.samples.get(name)
            lines.append(f"  {m.label:<44} {_fmt(result.metrics[name]):>8}"
                         + (f"   ({n} items)" if n else ""))
    kinds = result.details.get("stt_kinds") or {}
    if "stt_clarified" in result.info:
        lines.append(f"  wake retries recovered {result.info.get('wake_recovered', 0)}, "
                     f"Hinglish transcripts {result.info['stt_mixed']}, "
                     f"requests to repeat {result.info['stt_clarified']}")
    if len(kinds) > 1:
        lines.append("  speech-to-text word errors by kind:")
        lines += [f"    {kind:<42} {_fmt(k['wer']):>8}   ({k['clips']} clips)"
                  for kind, k in kinds.items()]
    for suite, why in result.skipped.items():
        lines.append(f"  {suite}: skipped, {why}")
    return "\n".join(lines)


def main(config, suites: list[str] | None = None, out: str | None = None, quiet: bool = False,
         compare_paths: list[str] | None = None) -> int:
    if compare_paths:
        before, after = (BenchResult.load(Path(p)) for p in compare_paths)
        v = compare(before, after)
        print("\n".join(v.lines()) or "No difference beyond noise.")
        return 0 if v.ok else 1
    progress = None if quiet else (lambda r: print("." if r is None or r.ok else "x", end="",
                                                   flush=True))
    if not quiet:
        print("Running the benchmark (a few minutes)...", flush=True)
    result = run_bench(config, suites, progress=progress)
    path = Path(out) if out else bench_dir(config) / "results" / time.strftime("%Y%m%d-%H%M%S.json")
    result.save(path)
    if not quiet:
        print("\n" + format_result(result))
        print(f"\nSaved: {path}")
    return 0
