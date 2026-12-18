// What really happened in the last few seconds, as hologram episodes for the sequencer
// (.kiro/specs/hologram-live-states). Only real data: spans (finished or running) and events.
//
//   voice.wake event             wake     (Nandi heard its name; "Yes?" right after belongs to it)
//   tts span                     speak
//   nandi.tool span              tool
//   nandi.turn span              think
//   stt span (running, or said to Nandi)   listen
//   a turn that failed           error    (an interruption isn't a failure)
//
// Background model calls (research, diagnosis) stay out: the hologram shows what Nandi does
// for you; the dial's dashed arcs show background work.
//
// Pure (structural types only), so it is tested under Node (test/episodes.test.ts).
import type { Episode } from "./sequencer";

export interface SpanLike {
  name: string; trace: string; id: string; start: number; end: number; ok: boolean;
  error?: string | null; attrs: Record<string, unknown>; addressed?: boolean; wake_ack?: boolean;
}
export interface EventLike { id: number; ts: number; kind: string }

/** How long a wake lasts as an episode (the "Yes?" itself is about 0.4 s). */
const WAKE_SECS = 0.4;
/** Speech starting this soon after a wake event is its "Yes?", not a reply. */
const ACK_WINDOW = 1.5;
/** Wake events this close together are one wake (the wake gate and the reply both report it). */
const WAKE_MERGE = 3;

const isAck = (text: unknown) => String(text ?? "").trim().replace(/\?$/, "") === "Yes";
const interrupted = (s: SpanLike) => !!s.attrs["nandi.cancelled"] || String(s.error ?? "").startsWith("TurnInterrupted");

export function episodesFrom(spans: readonly SpanLike[], events: readonly EventLike[], now: number, lookback = 10): Episode[] {
  const recent = (start: number, end: number) => start <= now + 1 && end > now - lookback;
  const out: Episode[] = [];
  const wakes: number[] = [];
  for (const e of [...events].filter(e => e.kind === "voice.wake").sort((a, b) => a.ts - b.ts)) {
    if (wakes.length && e.ts - wakes[wakes.length - 1] < WAKE_MERGE) continue;
    wakes.push(e.ts);
    if (recent(e.ts, e.ts + WAKE_SECS)) out.push({ key: `wake:${e.id}`, state: "wake", start: e.ts, end: e.ts + WAKE_SECS });
  }
  const ackOfWake = (s: SpanLike) => s.wake_ack || isAck(s.attrs.text) || wakes.some(w => s.start >= w - 0.2 && s.start <= w + ACK_WINDOW);
  for (const s of spans) {
    if (!recent(s.start, s.end) && !(s.name === "nandi.turn" && !s.ok && recent(s.end, s.end))) continue;
    const key = `${s.trace}/${s.id}`;
    if (s.name === "tts" && !ackOfWake(s)) out.push({ key, state: "speak", start: s.start, end: s.end });
    else if (s.name === "nandi.tool") out.push({ key, state: "tool", start: s.start, end: s.end });
    else if (s.name === "stt" && (s.addressed !== false || !isFinite(s.end))) out.push({ key, state: "listen", start: s.start, end: s.end });
    else if (s.name === "nandi.turn") {
      if (recent(s.start, s.end)) out.push({ key, state: "think", start: s.start, end: s.end });
      if (!s.ok && isFinite(s.end) && !interrupted(s) && recent(s.end, s.end))
        out.push({ key: `${key}:failed`, state: "error", start: s.end, end: s.end });
    }
  }
  return out;
}
