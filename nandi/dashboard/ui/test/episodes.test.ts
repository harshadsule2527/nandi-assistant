// Task 3.10: episodes come only from real spans and events, mapped as the design says.
import { test } from "node:test";
import assert from "node:assert/strict";
import { episodesFrom, type SpanLike } from "../src/episodes";

const span = (name: string, start: number, ms: number, more: Partial<SpanLike> = {}): SpanLike =>
  ({ name, trace: "t", id: `${name}@${start}`, start, end: start + ms / 1000, ok: true, error: null, attrs: {}, ...more });
const states = (eps: { state: string }[]) => eps.map(e => e.state);

test("a 23 ms tool run inside a turn gives think and tool", () => {
  const eps = episodesFrom([span("nandi.turn", 100, 30), span("nandi.tool", 100.005, 23, { attrs: { "nandi.tool": "system_control" } })], [], 101);
  assert.deepEqual(states(eps), ["think", "tool"]);
});

test("the wake and its 'Yes?' are one wake, then the reply speaks", () => {
  const events = [{ id: 1, ts: 50, kind: "voice.wake" }, { id: 2, ts: 50.2, kind: "voice.wake" }];   // gate + reply
  const spans = [span("tts", 50.3, 400), span("stt", 52, 1500), span("nandi.turn", 53.6, 900), span("tts", 54.6, 1800)];
  assert.deepEqual(states(episodesFrom(spans, events, 55)), ["wake", "listen", "think", "speak"]);
});

test("a running speech span right after a wake is the 'Yes?', even with no text yet", () => {
  const eps = episodesFrom([span("tts", 50.1, 0, { end: Infinity })], [{ id: 1, ts: 50, kind: "voice.wake" }], 50.2);
  assert.deepEqual(states(eps), ["wake"]);
});

test("a failed turn is an error; an interruption is not", () => {
  const failed = span("nandi.turn", 18, 2000, { ok: false, error: "RuntimeError: boom" });
  const cut = span("nandi.turn", 20, 1000, { ok: false, error: "TurnInterrupted: ", id: "cut" });
  const cancelled = span("nandi.turn", 22, 1000, { attrs: { "nandi.cancelled": true }, id: "c2" });
  const eps = episodesFrom([failed, cut, cancelled], [], 24);
  assert.deepEqual(eps.filter(e => e.state === "error").map(e => e.start), [20]);
});

test("speech overheard while asleep isn't listening; running speech is", () => {
  const eps = episodesFrom([span("stt", 10, 1000, { addressed: false }), span("stt", 12, 0, { end: Infinity })], [], 13);
  assert.deepEqual(states(eps), ["listen"]);
  assert.equal(eps[0].start, 12);
});

test("background model calls and old spans stay out", () => {
  const eps = episodesFrom([span("nandi.research.model", 10, 90000), span("nandi.tool", 1, 10)], [], 30);
  assert.deepEqual(eps, []);
});
