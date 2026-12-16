"""Mic recovery: reopening the mic and speakers when a device goes away or changes."""

from __future__ import annotations

import pytest

from nandi.voice.device_recovery import MicRecovery


# -- DeviceAudio.reopen, against a fake sounddevice ---------------------------------------

class Stream:
    def __init__(self, kind, device, **_):
        self.kind, self.device = kind, device
        self.active = False
        self.closed = False

    def start(self):
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        self.closed = True


class FakeSD:
    """sounddevice with a device list that only changes when PortAudio is re-initialized."""

    def __init__(self, mics):
        self.plugged = list(mics)        # what Windows has now
        self.listed = list(mics)         # what PortAudio read at its last initialize
        self.streams, self.reinits = [], 0

    def _terminate(self):
        self.listed = None

    def _initialize(self):
        self.listed = list(self.plugged)
        self.reinits += 1

    def _pick(self, device):
        if not self.listed:
            raise RuntimeError("Error querying device -1")
        if device is None:
            return self.listed[0]
        if device not in self.listed:
            raise RuntimeError(f"no device {device}")
        return device

    def InputStream(self, device=None, **kw):  # noqa: N802
        self.streams.append(Stream("in", self._pick(device), **kw))
        return self.streams[-1]

    def OutputStream(self, device=None, **kw):  # noqa: N802
        self.streams.append(Stream("out", "Speakers", **kw))
        return self.streams[-1]

    def query_devices(self, device=None, kind=None):
        return {"name": self._pick(device) if kind == "input" else "Speakers"}


def _device(sd, **kw):
    from nandi.voice.echo import DEVICE_RATE, DeviceAudio, EchoCanceller
    aec = EchoCanceller(rate=DEVICE_RATE, noise_suppression=False, high_pass_filter=False)
    return DeviceAudio(aec, lambda b: None, sd=sd, **kw)


def test_reopen_sees_a_headset_plugged_in_after_start():
    pytest.importorskip("livekit")
    sd = FakeSD(["Laptop Mic"])
    dev = _device(sd)
    dev.start()
    assert dev.device_names()["mic"] == "Laptop Mic"
    sd.plugged.insert(0, "Headset Mic")             # plugged in, and now the default
    names = dev.reopen()
    assert names == {"mic": "Headset Mic", "speakers": "Speakers"}
    assert sd.reinits == 1                           # PortAudio listed the devices again
    assert all(s.closed for s in sd.streams[:2]) and dev.running


def test_reopen_falls_back_to_the_defaults_when_the_named_mic_is_gone():
    pytest.importorskip("livekit")
    sd = FakeSD(["Laptop Mic", "Headset Mic"])
    dev = _device(sd, input_device="Headset Mic")
    dev.start()
    sd.plugged.remove("Headset Mic")
    assert dev.reopen()["mic"] == "Laptop Mic"


def test_reopen_with_no_mic_raises_and_leaves_nothing_open():
    pytest.importorskip("livekit")
    sd = FakeSD(["Laptop Mic"])
    dev = _device(sd)
    dev.start()
    sd.plugged.clear()
    with pytest.raises(RuntimeError):
        dev.reopen()
    assert not dev.running


def test_stream_stopped_on_its_own_is_seen():
    pytest.importorskip("livekit")
    sd = FakeSD(["Laptop Mic"])
    dev = _device(sd)
    dev.start()
    assert dev.streams_active()
    sd.streams[1].active = False                     # the device went away under it
    assert not dev.streams_active()


# -- MicRecovery, against a fake device ----------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class FakeDevice:
    def __init__(self, clock):
        self.clock = clock
        self.running = True
        self.active = True
        self.last_mic = clock()
        self.mics = ["Laptop Mic"]
        self.reopens = 0

    def streams_active(self):
        return self.running and self.active

    def device_names(self):
        return {"mic": self.mics[0] if self.mics else "", "speakers": "Speakers"}

    def reopen(self):
        self.reopens += 1
        if not self.mics:
            self.running = False
            raise RuntimeError("no input device")
        self.running = self.active = True
        self.last_mic = self.clock()
        return self.device_names()


def _recovery(dev, clock):
    told = []
    rec = MicRecovery(dev, stall_secs=3, watcher_factory=None, clock=clock, com_init=False,
                      notify=lambda title, text, spoken: told.append((title, spoken)))
    rec._names = dev.device_names()
    rec._stop.wait = lambda secs: False             # no real debounce sleeps in tests
    return rec, told


def test_healthy_mic_is_left_alone():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, told = _recovery(dev, clock)
    clock.t += 2.5
    dev.last_mic = clock.t - 0.02
    assert rec.check() is False and dev.reopens == 0 and told == []


def test_a_device_event_reopens_and_tells_you_the_new_mic():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, told = _recovery(dev, clock)
    dev.mics.insert(0, "Headset Mic")
    rec.device_changed("the default mic changed")
    assert rec.check() is True and dev.reopens == 1
    assert told == [("Nandi switched microphone", "Now listening on Headset Mic.")]
    assert rec.check() is False                      # handled once


def test_same_devices_after_an_event_reopen_quietly():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, told = _recovery(dev, clock)
    rec.device_changed("an audio device was added")  # e.g. a webcam's mic appeared
    assert rec.check() is True and told == []


def test_a_silent_mic_is_reopened():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, _ = _recovery(dev, clock)
    clock.t += 3.5                                   # no blocks since: gone after sleep
    assert rec.problem() == "the microphone stopped sending sound"
    assert rec.check() is True


def test_a_stopped_stream_is_reopened():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, _ = _recovery(dev, clock)
    dev.active = False
    assert rec.problem() == "an audio stream stopped"
    assert rec.check() is True


def test_no_mic_keeps_trying_with_backoff_and_says_so_once():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, told = _recovery(dev, clock)
    dev.mics.clear()
    dev.active = False
    assert rec.check() is False and dev.reopens == 1
    assert told == [("Nandi can't hear you", "I've lost the microphone. I'll keep trying.")]
    assert rec.check() is False and dev.reopens == 1   # waits 2 s before the next try
    clock.t += 2.1
    assert rec.check() is False and dev.reopens == 2   # then 3 s, 5 s, 10 s...
    assert len(told) == 1
    dev.mics.append("USB Mic")                        # plugged one in
    clock.t += 3.1
    assert rec.check() is True and dev.running
    assert told[-1] == ("Nandi can hear you again", "I can hear you again. Now listening on USB Mic.")


def test_notifications_at_most_once_a_minute():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, told = _recovery(dev, clock)
    for name in ("Headset Mic", "Laptop Mic", "Headset Mic"):
        dev.mics.insert(0, name)
        rec.device_changed("the default mic changed")
        rec.check()
        clock.t += 5
    assert len(told) == 1


def test_thread_starts_and_stops_with_the_watcher():
    clock = Clock()
    dev = FakeDevice(clock)
    events = []

    class Watcher:
        def __init__(self, on_change):
            events.append("made")

        def start(self):
            events.append("start")
            return True

        def close(self):
            events.append("close")

    rec = MicRecovery(dev, watcher_factory=Watcher, poll_secs=0.01, com_init=False)
    rec.start()
    import time
    time.sleep(0.1)
    rec.stop()
    assert events == ["made", "start", "close"]


def test_transport_stops_recovery_before_the_device():
    pytest.importorskip("pipecat")
    pytest.importorskip("livekit")
    from nandi.voice.aec_transport import EchoCancellingAudioTransport
    from nandi.voice.echo import DEVICE_RATE, EchoCanceller
    sd = FakeSD(["Laptop Mic"])
    t = EchoCancellingAudioTransport(EchoCanceller(rate=DEVICE_RATE, noise_suppression=False),
                                     sd=sd, recovery={"watcher_factory": None, "com_init": False})
    t.start_device()
    assert t.recovery._thread is not None
    t.stop_device()
    assert t.recovery._thread is None and not t.device.running


def test_a_reopen_in_progress_is_not_a_problem():
    clock = Clock()
    dev = FakeDevice(clock)
    rec, _ = _recovery(dev, clock)
    dev.running = False
    dev.reopening = True
    assert rec.problem() is None
