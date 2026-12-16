"""The voice process's control channel (nandi/voice/control.py): live levels and the mic mute.

The mute must be real and survive a restart, the levels must follow the sound, and nothing but
a local caller holding this run's token may read or change either. A slow or absent reader must
never hold up the voice process.
"""

import asyncio
import http.client
import json
import math
import time

import pytest

np = pytest.importorskip("numpy")

from nandi.voice import control  # noqa: E402
from nandi.voice.control import ControlServer, MuteStore, VoiceClient, VoiceMeter, level_of  # noqa: E402


def _tone(db: float, n: int = 1600) -> bytes:
    amp = 32767 * 10 ** (db / 20) * math.sqrt(2)      # a sine whose RMS is `db` dBFS
    x = amp * np.sin(np.arange(n) * 2 * np.pi * 440 / 16000)
    return np.clip(x, -32768, 32767).astype(np.int16).tobytes()


class _Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class _Config:
    def __init__(self, root):
        self.root = root

    def resolve_path(self, p):
        return self.root / p

    def get(self, *keys, default=None):
        return default


@pytest.fixture
def server(tmp_path):
    meter = VoiceMeter(MuteStore(tmp_path / "mic_muted.json"))
    srv = ControlServer(meter, tmp_path / "voice.json").start()
    yield srv
    srv.stop()


def _call(srv, method, path, body=None, headers=None, token=True):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3)
    h = {"Content-Type": "application/json", **({control.TOKEN_HEADER: srv.token} if token else {}), **(headers or {})}
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
    r = conn.getresponse()
    out = r.status, json.loads(r.read() or b"{}")
    conn.close()
    return out


# ---------------------------------------------------------------- levels

def test_levels_are_on_a_decibel_scale():
    assert level_of(b"") == 0.0
    assert level_of(bytes(3200)) == 0.0
    assert level_of(_tone(-20)) == pytest.approx(2 / 3, abs=0.02)
    assert level_of(_tone(-70)) == 0.0
    assert level_of(_tone(-0.5)) > 0.95


def test_a_level_holds_its_peak_then_falls_away():
    clock = _Clock()
    m = VoiceMeter(clock=clock)
    m.mic(0.8)
    m.mic(0.2)                                  # quieter, right after: the peak holds
    assert m.snapshot()["mic"] == pytest.approx(0.8)
    clock.t += control.RELEASE_SECS
    assert m.snapshot()["mic"] == pytest.approx(0.8 / math.e, abs=0.01)
    clock.t += 2
    assert m.snapshot()["mic"] < 0.01           # silence: no frames, and the level is gone
    m.speaker(0.5)
    assert m.snapshot()["speaker"] == pytest.approx(0.5)


# ---------------------------------------------------------------- the mute

def test_mute_reads_zero_and_survives_a_restart(tmp_path):
    store = MuteStore(tmp_path / "mic_muted.json")
    m = VoiceMeter(store)
    assert not m.muted
    m.mic(0.9)
    state = m.set_muted(True, by="dashboard")
    assert state["muted"] and state["mic"] == 0.0 and state["muted_by"] == "dashboard" and state["muted_at"]
    again = VoiceMeter(MuteStore(tmp_path / "mic_muted.json"))     # voice restarted
    assert again.muted and again.snapshot()["muted_by"] == "dashboard"
    again.set_muted(False, by="command line")
    assert not VoiceMeter(MuteStore(tmp_path / "mic_muted.json")).muted
    assert again.snapshot()["muted_at"] is None


def test_a_broken_mute_file_means_on(tmp_path):
    (tmp_path / "mic_muted.json").write_text("{not json", encoding="utf-8")
    assert not VoiceMeter(MuteStore(tmp_path / "mic_muted.json")).muted


# ---------------------------------------------------------------- the server

def test_server_writes_its_run_file_and_removes_it(tmp_path):
    srv = ControlServer(VoiceMeter(), tmp_path / "voice.json").start()
    info = json.loads((tmp_path / "voice.json").read_text(encoding="utf-8"))
    assert info["port"] == srv.port and info["token"] == srv.token
    srv.stop()
    assert not (tmp_path / "voice.json").exists()


def test_state_and_mute_over_http(server):
    status, state = _call(server, "GET", "/state")
    assert status == 200 and state["muted"] is False
    status, state = _call(server, "POST", "/mute", {"muted": True, "by": "dashboard"})
    assert status == 200 and state["muted"] is True and server.meter.muted
    assert _call(server, "POST", "/mute", {"muted": "yes"})[0] == 400
    assert _call(server, "POST", "/mute", {})[0] == 400
    assert _call(server, "GET", "/nothing")[0] == 404


def test_only_a_local_caller_with_the_token_gets_in(server):
    assert _call(server, "GET", "/state", token=False)[0] == 401
    assert _call(server, "GET", "/state", headers={control.TOKEN_HEADER: "wrong"})[0] == 401
    assert _call(server, "GET", "/state", headers={"Origin": "http://evil.example"})[0] == 403
    assert _call(server, "GET", "/state", headers={"Host": "evil.example"})[0] == 403
    assert _call(server, "POST", "/mute", {"muted": True}, token=False)[0] == 401
    assert not server.meter.muted


def test_stream_sends_snapshots_and_a_stalled_reader_blocks_nothing(server):
    with VoiceClient(server.run_path).stream() as resp:
        first = resp.readline().decode()
        assert first.startswith("data: ") and "muted" in json.loads(first[6:])
        # This reader now stops reading; the voice process must not wait for it.
        began = time.monotonic()
        server.meter.mic(0.5)
        status, _ = _call(server, "POST", "/mute", {"muted": True})
        assert status == 200 and time.monotonic() - began < 1.0
        # And the next snapshots say so.
        for _ in range(30):
            line = resp.readline().decode()
            if line.startswith("data: ") and json.loads(line[6:])["muted"]:
                break
        else:
            pytest.fail("the stream never reported the mute")


def test_client_says_when_voice_is_not_running(tmp_path):
    status, body = VoiceClient(tmp_path / "voice.json").request("GET", "/state")
    assert status == 503 and "isn't running" in body["error"]


# ---------------------------------------------------------------- `nandi mic`

def test_mic_command_talks_to_running_voice(server, tmp_path, capsys):
    cfg = _Config(tmp_path)
    (tmp_path / "data/run").mkdir(parents=True)
    server.run_path.replace(tmp_path / "data/run/voice.json")
    server.run_path = tmp_path / "data/run/voice.json"
    assert control.mic_command(cfg, "off") == 0
    assert server.meter.muted and "muted" in capsys.readouterr().out
    assert control.mic_command(cfg, "on") == 0
    assert not server.meter.muted
    assert control.mic_command(cfg, "status") == 0
    assert "listening" in capsys.readouterr().out


def test_mic_command_sets_the_next_start_when_voice_is_off(tmp_path, capsys):
    cfg = _Config(tmp_path)
    assert control.mic_command(cfg, "off") == 0
    assert "will start with the microphone muted" in capsys.readouterr().out
    assert MuteStore(control.mute_file(cfg)).read()["muted"]
    assert control.mic_command(cfg, "status") == 0
    assert "muted" in capsys.readouterr().out


# ---------------------------------------------------------------- the pipeline gate

def test_the_gate_silences_the_mic_while_muted_and_measures_it_otherwise(monkeypatch):
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import InputAudioRawFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

    from nandi.voice_pipecat import _build_mic_gate

    async def base(self, frame, direction):      # the base class's start-up bookkeeping
        return None

    monkeypatch.setattr(FrameProcessor, "process_frame", base)
    meter = VoiceMeter()
    gate, out = _build_mic_gate(meter), []

    async def push(frame, direction=FrameDirection.DOWNSTREAM):
        out.append(frame)

    gate.push_frame = push
    send = lambda audio: asyncio.run(gate.process_frame(  # noqa: E731
        InputAudioRawFrame(audio=audio, sample_rate=16000, num_channels=1), FrameDirection.DOWNSTREAM))

    loud = _tone(-10)
    send(loud)
    assert out[-1].audio == loud and meter.snapshot()["mic"] > 0.7
    meter.set_muted(True)
    send(loud)
    assert out[-1].audio == bytes(len(loud))       # silence, same length: timing kept
    assert meter.snapshot()["mic"] == 0.0


def test_the_speaker_meter_measures_what_is_written():
    from nandi.voice_pipecat import _meter_speaker

    class Out:
        async def write_audio_frame(self, frame):
            return True

    class Frame:
        audio = _tone(-6)

    meter, out = VoiceMeter(), Out()
    _meter_speaker(out, meter)
    assert asyncio.run(out.write_audio_frame(Frame())) is True
    assert meter.snapshot()["speaker"] > 0.85
