"""Pipecat transport for local mic + speakers with echo cancellation (see ``echo.py``).

A drop-in replacement for Pipecat's ``LocalAudioTransport`` (PyAudio): the same
pipeline stages, but the sound card is driven by ``DeviceAudio``, so Nandi's voice is
removed from the mic in step with what the speakers play. Needs Pipecat, so this
module is only imported by the Pipecat voice pipeline.
"""

from __future__ import annotations

import asyncio

from pipecat.frames.frames import InputAudioRawFrame, InterruptionFrame, OutputAudioRawFrame, StartFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams

from .echo import APM_RATE, DEVICE_RATE, DeviceAudio, EchoCanceller

# How far ahead of the speakers Pipecat may queue audio. Pipecat paces its output on
# write_audio_frame returning, as with a blocking sound card write; this much buffer
# rides out short event-loop stalls (no gaps in Nandi's voice) yet is dropped at once
# when you interrupt, so Nandi stops talking within about this long.
PLAY_AHEAD_SECS = 0.15


class EchoCancellingAudioTransport(BaseTransport):
    def __init__(self, canceller: EchoCanceller, *, input_device=None, output_device=None,
                 fixed_delay_ms: int = 0, sd=None, recovery: dict | None = None):
        super().__init__()
        self._params = TransportParams(audio_in_enabled=True, audio_out_enabled=True,
                                       audio_in_sample_rate=APM_RATE,
                                       audio_out_sample_rate=canceller.rate)
        self._input: _Input | None = None
        self._output: _Output | None = None
        self.device = DeviceAudio(canceller, self._on_mic, mic_rate=APM_RATE,
                                  device_rate=canceller.rate, input_device=input_device,
                                  output_device=output_device, fixed_delay_ms=fixed_delay_ms,
                                  sd=sd)
        # Reopen the devices when a headset is unplugged or the mic dies (device_recovery);
        # ``recovery`` is MicRecovery's keyword arguments, None to turn it off.
        self.recovery = None
        if recovery is not None:
            from .device_recovery import MicRecovery
            self.recovery = MicRecovery(self.device, **recovery)

    def start_device(self) -> None:
        self.device.start()
        if self.recovery is not None:
            self.recovery.start()

    def stop_device(self) -> None:
        if self.recovery is not None:
            self.recovery.stop()      # first: a deliberate stop isn't a lost device
        self.device.stop()

    def _on_mic(self, audio: bytes) -> None:
        if self._input is not None:
            self._input.deliver(audio)

    def input(self) -> FrameProcessor:
        if self._input is None:
            self._input = _Input(self, self._params)
        return self._input

    def output(self) -> FrameProcessor:
        if self._output is None:
            self._output = _Output(self, self._params)
        return self._output


class _Input(BaseInputTransport):
    def __init__(self, transport: EchoCancellingAudioTransport, params: TransportParams):
        super().__init__(params)
        self._transport = transport
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self, frame: StartFrame):
        await super().start(frame)
        if self.sample_rate != APM_RATE:
            raise ValueError(f"mic audio must be {APM_RATE} Hz, the pipeline asked for {self.sample_rate}")
        self._loop = self.get_event_loop()
        self._transport.start_device()
        await self.set_transport_ready(frame)

    def deliver(self, audio: bytes) -> None:
        """Echo-cancelled mic audio, from the sound card's thread."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        frame = InputAudioRawFrame(audio=audio, sample_rate=APM_RATE, num_channels=1)
        try:
            asyncio.run_coroutine_threadsafe(self.push_audio_frame(frame), loop)
        except RuntimeError:  # the loop closed between the check and the call
            pass

    async def cleanup(self):
        self._loop = None
        await super().cleanup()
        self._transport.stop_device()


class _Output(BaseOutputTransport):
    def __init__(self, transport: EchoCancellingAudioTransport, params: TransportParams):
        super().__init__(params)
        self._transport = transport

    async def start(self, frame: StartFrame):
        await super().start(frame)
        if self.sample_rate != self._transport.device.device_rate:
            raise ValueError(f"speaker audio must be {self._transport.device.device_rate} Hz, "
                             f"the pipeline asked for {self.sample_rate}")
        self._transport.start_device()
        await self.set_transport_ready(frame)

    async def write_audio_frame(self, frame: OutputAudioRawFrame) -> bool:
        device = self._transport.device
        if not device.running:
            return False
        device.play(frame.audio)
        while (ahead := device.buffered_secs() - PLAY_AHEAD_SECS) > 0:
            await asyncio.sleep(ahead)
        return True

    async def process_frame(self, frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InterruptionFrame):
            self._transport.device.clear()

    async def cleanup(self):
        await super().cleanup()
        self._transport.stop_device()


__all__ = ["DEVICE_RATE", "EchoCancellingAudioTransport", "PLAY_AHEAD_SECS"]
