"""Phase 3 of tuning the speech recogniser to your voice: ``nandi stt train``. The training
itself runs in WSL (NeMo on the GPU), so here it is faked; the dry run on real takes is the
end-to-end check."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import numpy as np
import pytest

from nandi.config import Config, load_config
from nandi.improve.bench import BenchResult
from nandi.improve.store import Trial
from nandi.stt import record, train
from nandi.stt.prompts import Prompt


def _config(tmp_path, **stt) -> Config:
    cfg = load_config()
    data = dict(cfg.data)
    data["bench"] = {**data.get("bench", {}), "dir": str(tmp_path / "bench")}
    data["stt"] = {**data.get("stt", {}), "train_dir": str(tmp_path / "train"),
                   "runs_dir": str(tmp_path / "runs"), "models_dir": str(tmp_path / "models"), **stt}
    data["improve"] = {**data.get("improve", {}), "enabled": True, "db_path": str(tmp_path / "improve.db"),
                       "trial_dir": str(tmp_path / "trials")}
    return Config(data, root=tmp_path)


def _session(root: Path, n: int, secs: float = 3.0, name: str = "s20261215-100000") -> list[Path]:
    """A folder of ``n`` saved takes, as ``nandi stt record --train`` writes them."""
    s = record._Session(root, "close", "test", "train")
    out = []
    for i in range(n):
        audio = np.zeros(int(16000 * (secs + 2)), np.float32)
        out.append(s.save(Prompt(f"train-x-{i:04d}", "apps", f"open app number {i}"), audio,
                          f"open app number {i}", speech_secs=secs))
    return out


def _bench(wer: float, **kinds) -> BenchResult:
    r = BenchResult()
    r.metrics["stt.wer"] = wer
    r.details["stt_kinds"] = {k: {"wer": v, "clips": 10} for k, v in kinds.items()}
    return r


# -- the takes --------------------------------------------------------------------------------

def test_about_a_tenth_is_held_back_and_a_take_never_changes_side(tmp_path, monkeypatch):
    # Session folders are named after the clock, and the split hashes those names: pin the
    # clock, or the count held back depends on when the test runs (51 of 300 at 17:31 on
    # 2026-12-16, outside the 15-45 asserted below).
    import time as _time

    real_strftime = _time.strftime
    fixed = _time.strptime("2026-12-15 10:00:00", "%Y-%m-%d %H:%M:%S")
    monkeypatch.setattr(record.time, "strftime", lambda fmt, t=None: real_strftime(fmt, fixed))
    _session(tmp_path / "train", 300)
    items = train.takes(tmp_path / "train")
    assert items[0].text == "open app number 0" and items[0].speech_secs == 3.0
    fit, held = train.split(items)
    assert 15 <= len(held) <= 45 and len(fit) + len(held) == 300
    assert not {t.wav for t in held} & {t.wav for t in fit}
    s = record._Session(tmp_path / "train", "far", "test", "train")
    for i in range(200):
        s.save(Prompt(f"p{i}", "apps", f"start thing {i}"), np.zeros(32000, np.float32),
               f"start thing {i}", speech_secs=1.0)
    fit_later, held_later = train.split(train.takes(tmp_path / "train"))
    assert {t.wav for t in held} <= {t.wav for t in held_later}
    assert {t.wav for t in fit} <= {t.wav for t in fit_later}


def test_a_small_set_still_holds_back_enough_to_judge_by(tmp_path):
    _session(tmp_path / "train", 12)
    fit, held = train.split(train.takes(tmp_path / "train"))
    assert len(held) >= train.MIN_VAL and len(fit) + len(held) == 12
    with pytest.raises(ValueError):
        train.split(train.takes(tmp_path / "train")[:9])


def test_paths_and_the_manifest_are_as_wsl_sees_them(tmp_path):
    assert train.to_wsl(Path("G:/Nandi_Assistant/data/x.wav")) == "/mnt/g/Nandi_Assistant/data/x.wav"
    wavs = _session(tmp_path / "train", 2)
    path = tmp_path / "m.jsonl"
    train.write_manifest(path, train.takes(tmp_path / "train"))
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["audio_filepath"] == train.to_wsl(wavs[0]) and rows[0]["text"] == "open app number 0"
    assert rows[0]["duration"] == pytest.approx(5.0)
    assert b"\r\n" not in path.read_bytes()                     # read on Linux


def test_the_wsl_command_runs_the_repo_script_offline(tmp_path):
    cmd = train.wsl_command(_config(tmp_path), "20261215-1000", tmp_path / "t.jsonl",
                            tmp_path / "v.jsonl", tmp_path / "out", 8, 4)
    assert cmd[:6] == ["wsl.exe", "-d", "Ubuntu-24.04", "--exec", "bash", "-c"]
    script = cmd[6]
    assert "HF_HUB_OFFLINE=1" in script and '"$HOME"/leo-stt/.venv/bin/python' in script
    assert train.to_wsl(train.SCRIPT) in script and "--epochs 8 --batch 4" in script
    assert '"$HOME"/leo-stt/runs/20261215-1000' in script


class _FakeProc:
    def __init__(self, lines, rc=0):
        self.stdout, self.rc = iter(lines), rc

    def wait(self):
        return self.rc


def test_run_wsl_logs_everything_and_passes_on_the_events(tmp_path):
    lines = ["NeMo noise\n", train.MARK + '{"event": "gpu", "name": "RTX", "free_gb": 5.6, '
             '"total_gb": 6.0}\n', train.MARK + "not json\n", train.MARK + '{"event": "done"}\n']
    events = []
    rc = train.run_wsl(["wsl.exe"], tmp_path / "log", events.append,
                       popen=lambda *a, **k: _FakeProc(lines))
    assert rc == 0 and [e["event"] for e in events] == ["gpu", "done"]
    assert "NeMo noise" in (tmp_path / "log").read_text(encoding="utf-8")
    assert "5.6 of 6.0 GB" in train.describe(events[0])
    assert "4.0%" in train.describe({"event": "epoch", "epoch": 2, "epochs": 8, "val_wer": 0.04,
                                     "secs": 30, "peak_gb": 4.1})
    assert train.describe({"event": "done"}) is None


# -- judging ----------------------------------------------------------------------------------

def test_only_clearly_fewer_errors_count_as_better():
    assert train.clearly_better(_bench(0.14), _bench(0.10))
    assert not train.clearly_better(_bench(0.14), _bench(0.13))          # within the noise
    assert not train.clearly_better(_bench(0.14), _bench(0.20))
    lines = train.report(_bench(0.14, apps=0.34), _bench(0.10, apps=0.12))
    assert "14.0%" in lines[1] and "10.0%" in lines[1] and "34.0%" in lines[2] and "12.0%" in lines[2]


# -- the command, with training faked -------------------------------------------------------

def _fake_training(events=("gpu", "stock", "epoch", "best", "exporting", "exported", "done"), rc=0):
    calls = []

    def run(cmd, log_path, on_event):
        # The real shell strips quotes around paths containing spaces or punctuation.
        argv = shlex.split(cmd[6])
        out = Path(argv[argv.index("--out") + 1].replace("/mnt/", "").replace("/", ":/", 1))
        out.mkdir(parents=True, exist_ok=True)
        (out / "tokens.txt").write_text("x 0\n", encoding="utf-8")
        log_path.write_text("training...\n", encoding="utf-8")
        for e in events:
            on_event({"event": e, "name": "RTX", "free_gb": 5.6, "total_gb": 6.0, "val_wer": 0.2,
                      "epoch": 1, "epochs": 1, "secs": 1, "peak_gb": 4, "int8_rel_diff": 0.01,
                      "message": "boom"})
        calls.append((cmd, out))
        return rc

    run.calls = calls
    return run


@pytest.fixture
def quiet_gpu(monkeypatch):
    monkeypatch.setattr(train, "free_gpu", lambda config: ["qwen2.5:7b-instruct"])
    monkeypatch.setattr("nandi.improve.adopt.other_runtimes", lambda config: [])


def test_not_enough_speech_means_no_training(tmp_path, quiet_gpu):
    config = _config(tmp_path)
    _session(tmp_path / "train", 20)                        # 1 minute
    lines = []
    assert train.train(config, run=_fake_training(), out=lines.append) == 1
    assert "not enough yet" in " ".join(lines)
    assert train.train(config, source=str(tmp_path / "train"), out=lines.append) == 2   # --from: dry only


def test_a_dry_run_trains_scores_and_deletes_the_model(tmp_path, monkeypatch, quiet_gpu):
    config = _config(tmp_path)
    _session(tmp_path / "rejected", 30)
    scores = iter([_bench(0.14), _bench(0.10)])
    monkeypatch.setattr(train, "score", lambda config, model: next(scores))
    fake = _fake_training()
    lines = []
    assert train.train(config, dry_run=True, source=str(tmp_path / "rejected"), run=fake,
                       out=lines.append) == 0
    [(cmd, model_dir)] = fake.calls
    assert model_dir.name.startswith(train.MODEL_PREFIX) and not model_dir.exists()
    [run_dir] = (tmp_path / "runs").iterdir()
    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    assert result["outcome"] == "dry run" and result["takes"] == 30 and len(result["held_back"]) >= 5
    assert (run_dir / "train.jsonl").exists() and (run_dir / "train.log").exists()
    text = "\n".join(lines)
    assert "Unloaded qwen2.5:7b-instruct" in text and "it would go on to a trial" in text


def test_a_failed_training_changes_nothing(tmp_path, monkeypatch, quiet_gpu):
    config = _config(tmp_path)
    _session(tmp_path / "rejected", 30)
    monkeypatch.setattr(train, "score", lambda config, model: _bench(0.14))
    fake = _fake_training(events=("gpu", "error"), rc=1)
    lines = []
    assert train.train(config, dry_run=True, source=str(tmp_path / "rejected"), run=fake,
                       out=lines.append) == 1
    assert not fake.calls[0][1].exists()
    assert "Training failed: boom" in "\n".join(lines) and "didn't finish" in "\n".join(lines)


def test_nandi_running_or_no_test_set_stops_it_before_training(tmp_path, monkeypatch):
    config = _config(tmp_path)
    _session(tmp_path / "rejected", 30)
    fake = _fake_training()
    monkeypatch.setattr("nandi.improve.adopt.other_runtimes", lambda config: [4242])
    lines = []
    assert train.train(config, dry_run=True, source=str(tmp_path / "rejected"), run=fake,
                       out=lines.append) == 1
    assert "Nandi is running (process 4242)" in "\n".join(lines) and not fake.calls
    monkeypatch.setattr("nandi.improve.adopt.other_runtimes", lambda config: [])
    monkeypatch.setattr(train, "score", lambda config, model: BenchResult())   # no test set
    assert train.train(config, dry_run=True, source=str(tmp_path / "rejected"), run=fake,
                       out=lines.append) == 1
    assert "without your test set" in lines[-1] and not fake.calls


def _enough(tmp_path):
    _session(tmp_path / "train", 100, secs=13.0)            # 21.7 minutes


def test_clearly_better_goes_to_self_improvement_as_a_setting(tmp_path, monkeypatch, quiet_gpu):
    config = _config(tmp_path)
    _enough(tmp_path)
    scores = iter([_bench(0.14), _bench(0.09)])
    monkeypatch.setattr(train, "score", lambda config, model: next(scores))
    tried = []

    def try_now(config, candidate):
        tried.append(candidate)
        candidate.id = 7
        return candidate, Trial(candidate_id=7, decision="adopt", reason="better on stt.wer")

    monkeypatch.setattr("nandi.improve.cycle.try_now", try_now)
    fake = _fake_training()
    lines = []
    assert train.train(config, run=fake, out=lines.append) == 0
    [c] = tried
    model_dir = fake.calls[0][1]
    assert c.kind == "setting" and c.origin == "stt-train" and c.owner_reason is None
    assert c.spec["key"] == "voice.stt.model"
    assert c.spec["value"] == model_dir.relative_to(tmp_path).as_posix()   # relative to Nandi's home
    assert "14.0% -> 9.0%" in c.title and model_dir.exists()
    assert "#7: adopt" in "\n".join(lines) and "improve switchover" in "\n".join(lines)


def test_not_better_or_rejected_by_the_trial_deletes_the_model(tmp_path, monkeypatch, quiet_gpu):
    config = _config(tmp_path)
    _enough(tmp_path)
    scores = iter([_bench(0.14), _bench(0.135), _bench(0.14), _bench(0.09)])
    monkeypatch.setattr(train, "score", lambda config, model: next(scores))

    def try_now(config, candidate):
        candidate.id = 8
        return candidate, Trial(candidate_id=8, decision="reject", reason="tools.pass_pct worse")

    monkeypatch.setattr("nandi.improve.cycle.try_now", try_now)
    for expect in ("Not clearly better", "was deleted"):
        fake = _fake_training()
        lines = []
        train.train(config, run=fake, out=lines.append)
        assert not fake.calls[0][1].exists() and expect in "\n".join(lines)


def test_without_self_improvement_it_says_how_to_switch(tmp_path, monkeypatch, quiet_gpu):
    config = _config(tmp_path)
    _enough(tmp_path)
    scores = iter([_bench(0.14), _bench(0.09)])
    monkeypatch.setattr(train, "score", lambda config, model: next(scores))
    fake = _fake_training()
    lines = []
    assert train.train(config, trial=False, run=fake, out=lines.append) == 0
    assert fake.calls[0][1].exists() and '[voice.stt]' in "\n".join(lines)


# -- the pieces it uses from elsewhere -----------------------------------------------------------

def test_try_now_remembers_the_candidate_and_tries_it_under_the_lock(tmp_path, monkeypatch):
    from nandi.improve import cycle
    from nandi.improve.candidates import setting_candidate

    config = _config(tmp_path)
    seen = []

    def fake_try(self, c):
        seen.append(c)
        return Trial(candidate_id=int(c.id), decision="reject", reason="no measurable gain")

    monkeypatch.setattr(cycle.Cycle, "try_candidate", fake_try)
    c = setting_candidate(config, "voice.stt.model", "models/asr/nandi-tuned-x", "stt-train")
    stored, trial = cycle.try_now(config, c, telemetry=object())
    assert stored.id and seen[0].key == c.key and trial.decision == "reject"
    with pytest.raises(ValueError):
        cycle.try_now(config, c, telemetry=object())                # the same change twice


def test_ollama_unload_all_asks_each_loaded_model_to_go(monkeypatch):
    from nandi.models import ollama_backend
    from nandi.models.ollama_backend import OllamaBackend

    backend = OllamaBackend("http://127.0.0.1:11434", "qwen2.5:7b-instruct")
    state = {"models": [{"name": "qwen2.5:7b-instruct"}]}
    posted = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def urlopen(req, timeout):
        posted.append(json.loads(req.data))
        state["models"] = []
        return _Resp()

    monkeypatch.setattr(backend, "_get_json", lambda path, timeout=3: dict(state))
    monkeypatch.setattr(ollama_backend.urllib.request, "urlopen", urlopen)
    assert backend.unload_all(sleep=lambda s: None) == ["qwen2.5:7b-instruct"]
    assert posted == [{"model": "qwen2.5:7b-instruct", "keep_alive": 0}]

    state["models"] = [{"name": "stuck"}]
    monkeypatch.setattr(ollama_backend.urllib.request, "urlopen", lambda req, timeout: _Resp())
    with pytest.raises(RuntimeError):
        backend.unload_all(wait_secs=0, sleep=lambda s: None)


def test_the_cli_has_stt_train(monkeypatch):
    import nandi.__main__ as cli
    import nandi.stt.train as stt_train

    seen = {}
    config = load_config()
    config.data["privacy"]["local_only"] = False
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(stt_train, "train", lambda config, **k: seen.update(k) or 0)
    assert cli.main(["stt", "train", "--dry-run", "--from", "data/stt/rejected", "--epochs", "3"]) == 0
    assert seen == {"dry_run": True, "source": "data/stt/rejected", "epochs": 3, "batch": None,
                    "trial": True}
