"""Echo cancellation (barge-in on speakers) and stopping an interrupted answer."""

import asyncio
import threading
import time

import numpy as np
import pytest

from nandi.config import Config

pytest.importorskip("livekit.rtc")

from nandi.voice.echo import (  # noqa: E402
    APM_RATE,
    DEVICE_RATE,
    FRAME_BYTES,
    DeviceAudio,
    EchoCanceller,
)

RATE = APM_RATE


def _speechlike(seconds: float, seed: int, amp: float = 0.25) -> np.ndarray:
    """Noise shaped by a slow on/off envelope: broadband like speech, with pauses."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    noise = np.convolve(rng.standard_normal(n), np.ones(6) / 6, mode="same")  # take the hiss off
    envelope = (np.sin(np.linspace(0, seconds * 2 * np.pi * 1.3, n)) > -0.3).astype(float)
    x = noise * envelope
    return (amp * 32767 * x / np.max(np.abs(x))).astype(np.int16)


def _db(x: np.ndarray) -> float:
    x = x.astype(np.float64)
    return 20 * np.log10(max(np.sqrt(np.mean(x * x)), 1.0))


def _run_room(far: np.ndarray, near: np.ndarray, delay_ms: int = 40, gain: float = 0.5):
    """Simulate speaker -> room -> mic, feeding the canceller frame by frame like Nandi does."""
    aec = EchoCanceller(noise_suppression=False, high_pass_filter=False)
    d = int(delay_ms * RATE / 1000)
    echo = np.concatenate([np.zeros(d), far[:-d] * gain]).astype(np.float64)
    mic = np.clip(echo + near, -32768, 32767).astype(np.int16)
    out = []
    for i in range(0, len(far) - 160 + 1, 160):
        aec.render(far[i:i + 160].tobytes())
        out.append(np.frombuffer(aec.capture(mic[i:i + 160].tobytes()), dtype=np.int16))
    return mic, np.concatenate(out), aec


def test_echo_is_removed_after_the_canceller_settles():
    far = _speechlike(8, seed=1)
    mic, cleaned, aec = _run_room(far, np.zeros(len(far)))
    tail = slice(-3 * RATE, None)                     # after a few seconds of adapting
    erle = _db(mic[tail]) - _db(cleaned[tail])
    assert erle > 15, f"only {erle:.1f} dB of echo removed"
    assert aec.render_frames == aec.capture_frames == len(far) // 160


def test_your_voice_survives_while_nandi_talks():
    far = _speechlike(10, seed=2)
    near = np.zeros(len(far))
    talk = slice(7 * RATE, 9 * RATE)                  # you start talking over Nandi at 7 s
    near[talk] = _speechlike(2, seed=3, amp=0.2)
    mic, cleaned, _ = _run_room(far, near)
    near_db, kept_db = _db(near[talk].astype(np.int16)), _db(cleaned[talk])
    leftover_echo = _db(cleaned[6 * RATE:7 * RATE])   # Nandi alone, just before
    assert kept_db > near_db - 6, "your voice was suppressed with the echo"
    assert kept_db > leftover_echo + 15, "your voice doesn't stand out from leftover echo"


def test_capture_works_in_whole_10ms_frames():
    aec = EchoCanceller()
    assert len(aec.capture(b"\x00" * (FRAME_BYTES * 3))) == FRAME_BYTES * 3
    assert len(aec.capture(b"\x00" * 400)) == FRAME_BYTES      # 80 bytes held back
    assert len(aec.capture(b"\x00" * 240)) == FRAME_BYTES      # 80 + 240 = one frame
    assert aec.capture(b"") == b""


def test_speaker_audio_at_other_rates_is_resampled():
    aec = EchoCanceller()
    one_second = np.zeros(22050, dtype=np.int16).tobytes()
    for i in range(0, len(one_second), 1764):               # 40 ms chunks, like Pipecat's output
        aec.render(one_second[i:i + 1764], 22050)
    assert 95 <= aec.render_frames <= 100                   # ~1 s of 10 ms frames


def test_canceller_rejects_rates_webrtc_cannot_run_at():
    with pytest.raises(ValueError):
        EchoCanceller(rate=22050)
    assert EchoCanceller(rate=DEVICE_RATE).frame_bytes == 960


# -- the sound card side: DeviceAudio, driven by a simulated sound card ------------------


class _TimeInfo:
    def __init__(self, now, adc_lag=0.03, dac_lead=0.05):
        self.currentTime = now
        self.inputBufferAdcTime = now - adc_lag
        self.outputBufferDacTime = now + dac_lead


class _FakeStream:
    def __init__(self, kind, callback, samplerate, blocksize, **_):
        self.kind, self.callback, self.samplerate, self.blocksize = kind, callback, samplerate, blocksize
        self.started = self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True


class _FakeSoundDevice:
    """Stands in for the sounddevice module; ``room`` plays the sound card's part."""

    def __init__(self):
        self.streams = []

    def OutputStream(self, **kw):  # noqa: N802 - sounddevice's names
        self.streams.append(_FakeStream("out", **kw))
        return self.streams[-1]

    def InputStream(self, **kw):  # noqa: N802
        self.streams.append(_FakeStream("in", **kw))
        return self.streams[-1]

    def room(self, seconds, near=None, delay_ms=60, gain=0.5):
        """Run the callbacks block by block as a sound card would: each block, the
        speaker callback fills what plays, and the mic records that echo ``delay_ms``
        later (plus ``near``, someone talking). Returns (mic recorded, speaker played)."""
        out = next(s for s in self.streams if s.kind == "out")
        inp = next(s for s in self.streams if s.kind == "in")
        rate, block = out.samplerate, out.blocksize
        d = int(delay_ms * rate / 1000)
        played = np.zeros(d, dtype=np.float64)
        mic_all = []
        for b in range(int(seconds * rate) // block):
            info = _TimeInfo(b * block / rate)
            buf = np.zeros((block, 1), dtype=np.int16)
            out.callback(buf, block, info, None)
            played = np.concatenate([played, buf[:, 0].astype(np.float64)])
            echo = played[b * block:(b + 1) * block] * gain
            if near is not None:
                echo = echo + near[b * block:(b + 1) * block]
            mic = np.clip(echo, -32768, 32767).astype(np.int16).reshape(-1, 1)
            mic_all.append(mic[:, 0])
            inp.callback(mic, block, info, None)
        return np.concatenate(mic_all), played[d:]


def _device(sd, **kw):
    got = []
    aec = EchoCanceller(rate=DEVICE_RATE, noise_suppression=False, high_pass_filter=False)
    dev = DeviceAudio(aec, got.append, sd=sd, **kw)
    return dev, got


def _speech_at(rate, seconds, seed, amp=0.25):
    """Speech-like audio at ``rate`` with no content above 8 kHz, like a voice (Piper's
    tops out at 11 kHz); full-band noise up to 24 kHz is nothing a mic or Nandi produces."""
    import soxr
    x = _speechlike(seconds, seed, amp).astype(np.float64)
    return np.clip(soxr.resample(x, RATE, rate), -32768, 32767).astype(np.int16)


def test_device_audio_cancels_nandi_in_the_sound_card_callbacks():
    sd = _FakeSoundDevice()
    dev, got = _device(sd)
    dev.start()
    dev.start()                                              # idempotent
    assert len(sd.streams) == 2 and all(s.started for s in sd.streams)
    assert sd.streams[0].blocksize == DEVICE_RATE * 20 // 1000
    nandi_voice = _speech_at(DEVICE_RATE, 8, seed=4)
    dev.play(nandi_voice.tobytes())
    mic, played = sd.room(9)
    assert np.array_equal(played[:len(nandi_voice)].astype(np.int16), nandi_voice)  # played as queued
    cleaned16 = np.frombuffer(b"".join(got), dtype=np.int16)
    assert abs(len(cleaned16) - len(mic) // 3) <= 480        # resampled 48 kHz -> 16 kHz
    tail_mic = mic[5 * DEVICE_RATE:8 * DEVICE_RATE]
    tail_clean = cleaned16[5 * RATE:8 * RATE]
    erle = _db(tail_mic) - _db(tail_clean)
    assert erle > 15, f"only {erle:.1f} dB of echo removed"
    # silence is fed to the canceller as well, so it always has the speaker's whole story
    assert dev.canceller.render_frames == dev.canceller.capture_frames == 9 * 100
    assert dev.canceller.stream_delay_ms == 80               # PortAudio's 30 ms in + 50 ms out
    dev.stop()
    assert all(s.closed for s in sd.streams) and not dev.running


def test_device_audio_keeps_your_voice_while_nandi_talks():
    sd = _FakeSoundDevice()
    dev, got = _device(sd)
    dev.start()
    dev.play(_speech_at(DEVICE_RATE, 10, seed=5).tobytes())
    near = np.zeros(10 * DEVICE_RATE)
    near[7 * DEVICE_RATE:9 * DEVICE_RATE] = _speech_at(DEVICE_RATE, 2, seed=6, amp=0.2)
    sd.room(10, near=near)
    cleaned16 = np.frombuffer(b"".join(got), dtype=np.int16)
    you = _db(cleaned16[7 * RATE:9 * RATE])
    leftover = _db(cleaned16[6 * RATE:7 * RATE])
    import soxr                                              # compare in the band Whisper gets
    near16 = soxr.resample(near, DEVICE_RATE, RATE)
    assert you > _db(near16[7 * RATE:9 * RATE]) - 6, "your voice was suppressed with the echo"
    assert you > leftover + 15


def test_device_audio_play_buffer_clear_and_fixed_delay():
    sd = _FakeSoundDevice()
    dev, _ = _device(sd, fixed_delay_ms=120)
    assert dev.canceller.stream_delay_ms == 120
    dev.start()
    dev.play(b"\x01\x00" * DEVICE_RATE)                       # 1 s
    assert dev.buffered_secs() == pytest.approx(1.0)
    dev.clear()                                              # you interrupted Nandi
    assert dev.buffered_secs() == 0
    dev.play(b"\x01\x00" * 100)                              # less than one block, then nothing
    sd.room(0.1)
    assert dev.underruns == 1 and dev.canceller.stream_delay_ms == 120


def test_a_failing_callback_does_not_stop_the_stream(monkeypatch):
    sd = _FakeSoundDevice()
    dev, _ = _device(sd)
    dev.start()
    monkeypatch.setattr(dev.canceller, "capture", lambda audio: 1 / 0)
    sd.room(0.1)                                             # would raise out of the callback
    assert dev.callback_errors == 5


def test_transport_paces_speaker_audio_and_drops_it_on_interruption(monkeypatch):
    pytest.importorskip("pipecat")
    from pipecat.frames.frames import InterruptionFrame, OutputAudioRawFrame
    from pipecat.processors.frame_processor import FrameDirection
    from pipecat.transports.base_output import BaseOutputTransport

    from nandi.voice.aec_transport import PLAY_AHEAD_SECS, EchoCancellingAudioTransport

    async def pipecat_part(self, frame, direction):          # not running in a pipeline here
        pass
    monkeypatch.setattr(BaseOutputTransport, "process_frame", pipecat_part)

    sd = _FakeSoundDevice()
    transport = EchoCancellingAudioTransport(
        EchoCanceller(rate=DEVICE_RATE), sd=sd)
    out = transport.output()
    assert transport.input() is transport.input()
    dev = transport.device

    async def run():
        frame = OutputAudioRawFrame(audio=b"\x00\x00" * 4800, sample_rate=DEVICE_RATE,
                                    num_channels=1)
        assert not await out.write_audio_frame(frame)        # devices not open yet
        dev.start()
        assert await out.write_audio_frame(frame)            # 100 ms: under the play-ahead
        assert dev.buffered_secs() == pytest.approx(0.1)

        async def drain():                                   # the sound card playing
            while dev.buffered_secs() > 0:
                await asyncio.sleep(0.02)
                sd.room(0.02)
        drainer = asyncio.create_task(drain())
        await out.write_audio_frame(frame)                   # waits until it fits
        assert dev.buffered_secs() <= PLAY_AHEAD_SECS + 0.03
        await drainer
        dev.play(b"\x00\x00" * DEVICE_RATE)
        await out.process_frame(InterruptionFrame(), FrameDirection.DOWNSTREAM)
        assert dev.buffered_secs() == 0

    asyncio.run(run())


def test_setup_picks_echo_cancellation_or_falls_back(monkeypatch):
    pytest.importorskip("pipecat")
    import nandi.voice.echo as echo_mod
    from nandi.voice_pipecat import setup_echo_cancellation

    cfg = lambda mode: Config({"voice": {"echo_cancellation": mode}}, None)  # noqa: E731
    aec = setup_echo_cancellation(cfg("auto"))
    assert isinstance(aec, EchoCanceller) and aec.rate == DEVICE_RATE
    assert setup_echo_cancellation(cfg("off")) is None
    monkeypatch.setattr(echo_mod, "echo_cancellation_available", lambda: False)
    assert setup_echo_cancellation(cfg("auto")) is None       # half-duplex mute instead
    with pytest.raises(RuntimeError, match="livekit"):
        setup_echo_cancellation(cfg("on"))


# -- stopping an answer you talked over -------------------------------------------------


def test_relay_streams_chunks_in_order():
    pytest.importorskip("pipecat")
    from nandi.voice_pipecat import relay_stream

    got = []

    async def push(chunk):
        got.append(chunk)

    asyncio.run(relay_stream(lambda: iter(["Hello", " there", "."]), push))
    assert got == ["Hello", " there", "."]


def test_barge_in_stops_the_model_and_closes_the_turn():
    pytest.importorskip("pipecat")
    from nandi.voice_pipecat import relay_stream

    produced, closed = [], threading.Event()

    def slow_answer():
        try:
            for i in range(1000):
                produced.append(i)
                time.sleep(0.01)
                yield f"word{i} "
        finally:
            closed.set()                       # the orchestrator saves history and ends the request here

    async def main():
        got = []

        async def push(chunk):
            got.append(chunk)

        task = asyncio.create_task(relay_stream(slow_answer, push))
        await asyncio.sleep(0.15)
        task.cancel()                          # what Pipecat does when you start talking
        with pytest.raises(asyncio.CancelledError):
            await task
        return got

    got = asyncio.run(main())
    assert got and closed.wait(2)
    stopped_at = len(produced)
    time.sleep(0.1)
    assert len(produced) == stopped_at < 100   # it stopped, instead of finishing all 1000


def test_barge_in_while_the_model_picks_a_tool_skips_the_tool():
    """The tool runs with nothing yielded, so closing the generator at its next chunk
    is too late: the shared stop flag must reach the orchestrator before the action."""
    pytest.importorskip("pipecat")
    from nandi.orchestrator import TurnInterrupted
    from nandi.voice_pipecat import relay_stream

    stop, ran, thinking = threading.Event(), [], threading.Event()

    def turn():                                 # stands in for orchestrator.handle_stream
        thinking.set()
        time.sleep(0.2)                         # the model is choosing a tool...
        if stop.is_set():                       # ...what Orchestrator._stop_if checks
            raise TurnInterrupted()
        ran.append("write_document")
        yield "I wrote it."

    async def main():
        got = []

        async def push(chunk):
            got.append(chunk)

        task = asyncio.create_task(relay_stream(turn, push, stop=stop))
        while not thinking.is_set():
            await asyncio.sleep(0.01)
        task.cancel()                           # you talk over Nandi
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)
        return got

    got = asyncio.run(main())
    assert stop.is_set() and not ran and not got


def test_an_interrupted_turn_is_not_reported_as_an_error():
    pytest.importorskip("pipecat")
    from nandi.orchestrator import TurnInterrupted
    from nandi.voice_pipecat import relay_stream

    def interrupted():
        yield "Sure, "
        raise TurnInterrupted()

    got = []

    async def push(chunk):
        got.append(chunk)

    asyncio.run(relay_stream(interrupted, push))
    assert got == ["Sure, "]                     # no "Sorry, something went wrong"


def test_an_orchestrator_error_is_spoken_not_raised():
    pytest.importorskip("pipecat")
    from nandi.voice_pipecat import relay_stream

    def broken():
        yield "Let me "
        raise RuntimeError("Ollama went away")

    got = []

    async def push(chunk):
        got.append(chunk)

    asyncio.run(relay_stream(broken, push))
    assert got == ["Let me ", "Sorry, something went wrong. Ollama went away"]
