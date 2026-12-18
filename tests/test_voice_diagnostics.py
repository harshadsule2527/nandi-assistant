"""Voice outcome diagnostics (spec system-audit-voice-fix, task 3.3; Requirement 2.5).

Every voice turn outcome must leave exactly one `voice.outcome` event with numbers only (never the
transcript), an unknown kind must be dropped without raising, and the dashboard home page must show
Unknown (None) until something has been reported.
"""

import json

import pytest

pytest.importorskip("opentelemetry.sdk")

from nandi.dashboard import data  # noqa: E402
from nandi.observability import TelemetryStore, events  # noqa: E402
from nandi.observability.events import EventSink  # noqa: E402
from nandi.voice import diagnostics  # noqa: E402

TRANSCRIPT = "hey nandi what is the weather in pune"


@pytest.fixture
def store(tmp_path):
    st = TelemetryStore(tmp_path / "telemetry.db")
    yield st
    st.close()


@pytest.fixture
def sink(store, monkeypatch):
    """A real event writer installed as this process's sink, as `start_events` would do."""
    pid = store.register_process(4321, "nandi-voice", "pytest", "host", "0", 10)
    s = EventSink(store, "nandi-voice", pid, flush_secs=0.02)
    monkeypatch.setattr(events, "_sink", s)
    monkeypatch.setattr(diagnostics, "_latest", None)
    yield s
    s.close()


def _outcomes(store):
    return store._conn.execute(
        "SELECT kind, name, status, summary, details FROM events WHERE kind = ? ORDER BY id",
        (diagnostics.EVENT_KIND,)).fetchall()


@pytest.mark.parametrize("kind", diagnostics.OUTCOME_KINDS)
def test_each_outcome_kind_emits_one_event_with_numbers_only(kind, store, sink):
    detail = {"vad_ms": 812.4, "rms": 431.27, "transcript_len": len(TRANSCRIPT), "score": 0.61234,
              "text": TRANSCRIPT, "transcript": TRANSCRIPT}          # text passed by mistake
    diagnostics.emit_voice_outcome(kind, detail)
    assert sink.flush()
    rows = _outcomes(store)
    assert len(rows) == 1
    ev_kind, name, status, summary, details = rows[0]
    assert (ev_kind, name, summary) == ("voice.outcome", "voice", kind)
    assert status == ("ok" if kind == "woke" else "info")
    payload = json.loads(details)
    assert set(payload) == {"kind", "ts", "vad_ms", "rms", "transcript_len", "score"}
    assert payload["kind"] == kind
    assert (payload["vad_ms"], payload["rms"], payload["transcript_len"]) == (812, 431.3, len(TRANSCRIPT))
    assert payload["score"] == 0.612
    assert TRANSCRIPT not in details and "weather" not in details
    assert diagnostics.latest_outcome()["kind"] == kind
    assert diagnostics.terminal_cause() == diagnostics.LABELS[kind]


def test_missing_numbers_are_none_and_score_is_left_out(store, sink):
    diagnostics.emit_voice_outcome("no_speech", {"rms": float("nan"), "vad_ms": True})
    assert sink.flush()
    payload = json.loads(_outcomes(store)[0][4])
    assert payload["vad_ms"] is None and payload["rms"] is None and payload["transcript_len"] is None
    assert "score" not in payload


def test_an_unknown_kind_emits_nothing_and_does_not_raise(store, sink):
    diagnostics.emit_voice_outcome("bogus_kind", {"rms": 10})
    diagnostics.emit_voice_outcome(None)            # type: ignore[arg-type]
    assert sink.flush()
    assert _outcomes(store) == []
    assert diagnostics.latest_outcome() is None
    assert diagnostics.terminal_cause() == ""


def test_with_observability_off_it_still_does_not_raise(monkeypatch):
    monkeypatch.setattr(events, "_sink", None)
    monkeypatch.setattr(diagnostics, "_latest", None)
    diagnostics.emit_voice_outcome("muted")
    assert diagnostics.latest_outcome()["kind"] == "muted"
    assert diagnostics.terminal_cause() == "microphone muted"


def test_latest_outcome_is_the_newest(store, sink):
    diagnostics.emit_voice_outcome("no_wake_phrase", {"transcript_len": 5})
    diagnostics.emit_voice_outcome("woke", {"score": 0.9})
    assert diagnostics.latest_outcome()["kind"] == "woke"
    assert diagnostics.terminal_cause() == "woke up"
    assert sink.flush()
    assert [r[3] for r in _outcomes(store)] == ["no_wake_phrase", "woke"]


def test_empty_outcome_splits_silence_from_unrecognised_speech(store, sink):
    import numpy as np

    silence = np.zeros(1600, dtype=np.int16).tobytes()
    speech = (np.ones(3200, dtype=np.int16) * 1000).tobytes()
    diagnostics.emit_empty_outcome(silence)
    diagnostics.emit_empty_outcome(speech)
    assert sink.flush()
    rows = _outcomes(store)
    assert [r[3] for r in rows] == ["no_speech", "empty_transcript"]
    second = json.loads(rows[1][4])
    assert second["vad_ms"] == 200 and second["rms"] == 1000.0 and second["transcript_len"] == 0


def test_dashboard_summary_shows_unknown_until_reported_then_the_latest(store, sink, tmp_path):
    stores = data.Stores(store.path, tmp_path / "nandi.db")
    assert data.summary(stores)["voice_outcome"] is None
    diagnostics.emit_voice_outcome("speaker_below_threshold", {"score": 0.41, "transcript_len": 9})
    assert sink.flush()
    got = data.summary(stores)["voice_outcome"]
    assert got["kind"] == "speaker_below_threshold" and got["score"] == 0.41
    assert got["transcript_len"] == 9 and "rms" not in got


def test_dashboard_summary_with_the_store_missing_has_no_voice_outcome(tmp_path):
    s = data.summary(data.Stores(tmp_path / "none.db", tmp_path / "nandi.db"))
    assert s["voice_outcome"] is None
