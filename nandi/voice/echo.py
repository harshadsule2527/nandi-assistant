"""Acoustic echo cancellation, so Nandi can listen while it talks on speakers.

Without it, the microphone hears Nandi's own voice from the speakers. Nandi's voice
detection then takes that for you speaking: Nandi interrupts itself and answers its
own words. The fallback is to mute the mic whenever Nandi talks (half-duplex), which
also means you can't interrupt it.

``EchoCanceller`` wraps WebRTC's audio processing module (the echo canceller used
in Chrome and most video-call apps; prebuilt in the ``livekit`` package). It needs
two signals, in 10 ms frames:

* ``render(audio, rate)``: what is going to the speakers (the reference);
* ``capture(audio)``: what the mic hears, returned with the reference's echo removed.

WebRTC only works if those two arrive in step with the sound card: each speaker
frame as it is played, each mic frame as it is recorded. The first version fed it
from Pipecat's audio filters, which run on the asyncio event loop; in a live session
the loop stalls while a reply is being generated, the two streams drifted apart at
the start of every reply, and Nandi heard (and answered) its own first words.
``DeviceAudio`` therefore opens the mic and speakers itself (``sounddevice``) and
calls the canceller from the sound card's own callbacks, the way WebRTC is used in
browsers and livekit's ``MediaDevices``: the speaker callback feeds every block it
plays, silence included, and the mic callback cleans every block it records, with
the device delay PortAudio reports as a hint.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np

from ..logging_setup import get_logger

log = get_logger("nandi.voice.echo")

APM_RATES = (16000, 32000, 48000)   # rates WebRTC's processing runs at natively
APM_RATE = 16000
FRAME_SAMPLES = APM_RATE // 100      # 10 ms at 16 kHz
FRAME_BYTES = FRAME_SAMPLES * 2      # 16-bit mono
DEVICE_RATE = 48000                  # sound card rate for DeviceAudio (full-band speech)
BLOCK_MS = 20                        # sound card callback size


def echo_cancellation_available() -> bool:
    try:
        from livekit import rtc  # noqa: F401
        import sounddevice  # noqa: F401
        import soxr  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 - ImportError, or a native library that won't load
        return False


class EchoCanceller:
    def __init__(self, rate: int = APM_RATE, noise_suppression: bool = True,
                 high_pass_filter: bool = True, auto_gain_control: bool = False,
                 stream_delay_ms: int = 0):
        if rate not in APM_RATES:
            raise ValueError(f"echo cancellation runs at {APM_RATES} Hz, not {rate}")
        from livekit import rtc

        self._rtc = rtc
        self._apm = rtc.AudioProcessingModule(echo_cancellation=True,
                                              noise_suppression=noise_suppression,
                                              high_pass_filter=high_pass_filter,
                                              auto_gain_control=auto_gain_control)
        self.rate = rate
        self.frame_samples = rate // 100
        self.frame_bytes = self.frame_samples * 2
        self.stream_delay_ms = int(stream_delay_ms)
        self._capture_buf = bytearray()
        self._render_buf = bytearray()
        self._resamplers: dict[int, object] = {}
        self._lock = threading.Lock()   # the mic and speaker sides run on different threads
        self.capture_frames = 0
        self.render_frames = 0

    def set_stream_delay_ms(self, delay_ms: float) -> None:
        """Speaker-to-mic delay hint (sound card buffers); WebRTC refines it itself."""
        self.stream_delay_ms = max(0, int(delay_ms))

    def _frame(self, chunk: bytearray):
        return self._rtc.AudioFrame(chunk, self.rate, 1, self.frame_samples)

    def capture(self, audio: bytes) -> bytes:
        """Mic audio (at ``rate``, 16-bit mono) in, echo-cancelled audio out.

        Works in whole 10 ms frames: a remainder is held for the next call, so the
        output can be up to 10 ms shorter than the input (never longer overall).
        """
        out = bytearray()
        with self._lock:
            self._capture_buf += audio
            while len(self._capture_buf) >= self.frame_bytes:
                chunk = bytearray(self._capture_buf[:self.frame_bytes])
                del self._capture_buf[:self.frame_bytes]
                frame = self._frame(chunk)
                if self.stream_delay_ms:
                    self._apm.set_stream_delay_ms(self.stream_delay_ms)
                self._apm.process_stream(frame)
                out += bytes(frame.data)
                self.capture_frames += 1
        return bytes(out)

    def reset_buffers(self) -> None:
        """Drop buffered partial frames and resampler state (e.g. after device reopen)."""
        with self._lock:
            self._capture_buf.clear()
            self._render_buf.clear()
            self._resamplers.clear()

    def render(self, audio: bytes, sample_rate: int | None = None) -> None:
        """Speaker audio (16-bit mono, any rate): what the echo will sound like."""
        with self._lock:
            if sample_rate and sample_rate != self.rate:
                audio = self._resample(audio, sample_rate)
            self._render_buf += audio
            while len(self._render_buf) >= self.frame_bytes:
                chunk = bytearray(self._render_buf[:self.frame_bytes])
                del self._render_buf[:self.frame_bytes]
                self._apm.process_reverse_stream(self._frame(chunk))
                self.render_frames += 1

    def _resample(self, audio: bytes, sample_rate: int) -> bytes:
        import numpy as np
        import soxr

        audio = audio[: len(audio) // 2 * 2]
        if not audio:
            return b""
        stream = self._resamplers.get(sample_rate)
        if stream is None:
            stream = self._resamplers[sample_rate] = soxr.ResampleStream(
                sample_rate, self.rate, 1, dtype="int16")
        return stream.resample_chunk(np.frombuffer(audio, dtype=np.int16)).tobytes()


class DeviceAudio:
    """The mic and speakers, with echo cancellation done in the sound card's callbacks.

    ``play(audio)`` queues speaker audio (``device_rate``, 16-bit mono); the speaker
    callback plays it, or silence when there is none, and feeds exactly what it plays
    to the canceller. The mic callback cancels the echo in each recorded block and
    hands the result, resampled to ``mic_rate``, to ``on_mic`` (on PortAudio's thread).

    ``fixed_delay_ms`` > 0 uses that speaker-to-mic delay hint instead of the one
    PortAudio reports. ``sd`` is the sounddevice module (replaceable in tests).
    """

    def __init__(self, canceller: EchoCanceller, on_mic: Callable[[bytes], None], *,
                 mic_rate: int = APM_RATE, device_rate: int = DEVICE_RATE,
                 block_ms: int = BLOCK_MS, input_device: int | str | None = None,
                 output_device: int | str | None = None, fixed_delay_ms: int = 0, sd=None):
        if canceller.rate != device_rate:
            raise ValueError("the canceller must run at the sound card rate")
        if sd is None:
            import sounddevice as sd
        self._sd = sd
        self.canceller = canceller
        self._on_mic = on_mic
        self.mic_rate = mic_rate
        self.device_rate = device_rate
        self._block = device_rate * block_ms // 1000
        self._devices = (input_device, output_device)
        self._fixed_delay_ms = int(fixed_delay_ms)
        if fixed_delay_ms:
            canceller.set_stream_delay_ms(fixed_delay_ms)
        self._play_buf = bytearray()
        self._play_lock = threading.Lock()
        self._output_delay = 0.0
        self._mic_resampler = None
        if mic_rate != device_rate:
            import soxr
            self._mic_resampler = soxr.ResampleStream(device_rate, mic_rate, 1, dtype="int16")
        self._streams: list = []
        self._state_lock = threading.Lock()
        self.callback_errors = 0
        self.underruns = 0      # speaker blocks that ran out of audio mid-reply
        self.last_mic = 0.0     # time.monotonic() of the last mic block (device_recovery)
        # One reopen at a time: two would reset PortAudio under each other (it crashes).
        self._reopen_lock = threading.Lock()
        self.reopening = False

    # -- control (any thread) --------------------------------------------------------

    @property
    def running(self) -> bool:
        return bool(self._streams)

    def start(self) -> None:
        """Open and start both streams (no-op if already running)."""
        with self._state_lock:
            if self._streams:
                return
            common = dict(samplerate=self.device_rate, channels=1, dtype="int16",
                          blocksize=self._block)
            out = self._sd.OutputStream(device=self._devices[1], callback=self._speaker_callback,
                                        **common)
            try:
                inp = self._sd.InputStream(device=self._devices[0], callback=self._mic_callback,
                                           **common)
            except Exception:
                out.close()
                raise
            try:
                out.start()
                inp.start()
            except Exception:
                for s in (inp, out):
                    try:
                        s.stop()
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        s.close()
                    except Exception:  # noqa: BLE001
                        pass
                raise
            self._streams = [out, inp]
            self.last_mic = time.monotonic()
            log.info("audio devices open with echo cancellation",
                     extra={"rate": self.device_rate, "block": self._block, **self.device_names()})

    def stop(self) -> None:
        with self._state_lock:
            streams, self._streams = self._streams, []
        self.clear()
        for stream in streams:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001 - closing a device that already went away
                log.debug("closing audio stream failed", exc_info=True)

    def streams_active(self) -> bool:
        """False when a stream has stopped on its own (its device went away)."""
        with self._state_lock:
            return bool(self._streams) and all(getattr(s, "active", True) for s in self._streams)

    def device_names(self) -> dict:
        """{"mic": name, "speakers": name} of the devices in use (or the defaults)."""
        names = {}
        for key, kind, device in (("mic", "input", self._devices[0]),
                                  ("speakers", "output", self._devices[1])):
            try:
                names[key] = str(self._sd.query_devices(device, kind=kind)["name"])
            except Exception:  # noqa: BLE001 - no such device right now
                names[key] = ""
        return names

    def reopen(self) -> dict:
        """Close both streams, have PortAudio list the devices again (it reads the list
        once, so a headset plugged in later is invisible until then), and open the
        configured devices, or the current Windows defaults, again. Returns
        ``device_names()``; raises if no device can be opened (nothing is left open)."""
        with self._reopen_lock:
            self.reopening = True
            try:
                return self._reopen()
            finally:
                self.reopening = False

    def _reopen(self) -> dict:
        self.stop()
        self.clear()
        self.canceller.reset_buffers()
        if self.mic_rate != self.device_rate:
            import soxr
            self._mic_resampler = soxr.ResampleStream(
                self.device_rate, self.mic_rate, 1, dtype="int16")
        refresh = getattr(self._sd, "_terminate", None), getattr(self._sd, "_initialize", None)
        if all(refresh):
            try:
                refresh[0]()
            finally:
                refresh[1]()
        try:
            self.start()
        except Exception:
            if self._devices == (None, None):
                raise
            # A named device that's gone: the defaults are better than no mic at all.
            log.warning("configured audio devices unavailable; using the Windows defaults",
                        extra={"devices": list(self._devices)})
            self._devices = (None, None)
            self.start()
        return self.device_names()

    def play(self, audio: bytes) -> None:
        with self._play_lock:
            self._play_buf += audio

    def buffered_secs(self) -> float:
        with self._play_lock:
            return len(self._play_buf) / 2 / self.device_rate

    def clear(self) -> None:
        """Drop speaker audio not played yet (you interrupted Nandi)."""
        with self._play_lock:
            self._play_buf.clear()

    # -- sound card callbacks (PortAudio threads) ----------------------------------

    def _speaker_callback(self, outdata, frames, time_info, status) -> None:
        try:
            need = frames * 2
            with self._play_lock:
                had = len(self._play_buf)
                chunk = bytes(self._play_buf[:need])
                del self._play_buf[:need]
            if 0 < had < need:
                self.underruns += 1
            if len(chunk) < need:
                chunk += b"\x00" * (need - len(chunk))
            outdata[:, 0] = np.frombuffer(chunk, dtype=np.int16)
            delay = _seconds(time_info, "outputBufferDacTime") - _seconds(time_info, "currentTime")
            if 0 <= delay < 1:
                self._output_delay = delay
            self.canceller.render(chunk)
        except Exception:  # noqa: BLE001 - an exception here would stop the speaker stream
            self._callback_failed("speaker")

    def _mic_callback(self, indata, frames, time_info, status) -> None:
        self.last_mic = time.monotonic()
        try:
            if not self._fixed_delay_ms:
                delay = (_seconds(time_info, "currentTime")
                         - _seconds(time_info, "inputBufferAdcTime") + self._output_delay)
                if 0 < delay < 1:
                    self.canceller.set_stream_delay_ms(delay * 1000)
            clean = self.canceller.capture(bytes(indata))
            if self._mic_resampler is not None and clean:
                clean = self._mic_resampler.resample_chunk(
                    np.frombuffer(clean, dtype=np.int16)).tobytes()
            if clean:
                self._on_mic(clean)
        except Exception:  # noqa: BLE001 - an exception here would stop the mic stream
            self._callback_failed("mic")

    def _callback_failed(self, side: str) -> None:
        self.callback_errors += 1
        if self.callback_errors in (1, 10, 100) or self.callback_errors % 1000 == 0:
            log.exception("%s audio callback failed (%d so far)", side, self.callback_errors)


def _seconds(time_info, name: str) -> float:
    try:
        return float(getattr(time_info, name))
    except (AttributeError, TypeError, ValueError):
        return 0.0
