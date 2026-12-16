// What the views draw, derived from the live store: turns, lane segments, model calls, health
// over time. Ported from the approved mockup's data layer; rebuilt only when the store changes.

import { store, type Span, type Health, type Diagnosis } from "./store";
import type { Lane } from "./util";
import { LANES } from "./util";

export interface Seg extends Span {
  end: number;          // Infinity while running
  lane: Lane;
  bg: boolean;          // a background model call (research, diagnosis), not a turn's
  track: number;
}
export interface Model {
  version: number;
  spans: (Span & { end: number })[];
  turns: (Span & { end: number })[];
  turnTraces: Set<string>;
  segs: Seg[];
  tracks: Record<Lane, number>;
  modelCalls: (Span & { end: number })[];
  checks: string[];
  turnOf: (s: Span) => string | null;
  requestOf: (t: Span & { end: number }) => (Span & { end: number }) | undefined;
  replyOf: (t: Span) => (Span & { end: number }) | undefined;
  kidsOf: (trace: string) => (Span & { end: number })[];
  moments: number[];
}

export const JOB: Record<string, string> = { "nandi.research.model": "Research job", "nandi.diagnosis.model": "Diagnosis" };
export const CHECK_NAMES: Record<string, string> = {
  ollama: "Ollama", config: "Config files", mcp: "MCP servers", database: "Database", disk: "Disk",
  turn_errors: "Failed turns", latency: "Reply time", components: "Supervised parts",
};
export const checkName = (c: string): string => CHECK_NAMES[c] || c;
export const LATENCY_WARN_MS = 5000;   // [health] latency_warn_ms default (nandi/health/checks.py)
const MODEL_SPANS = ["nandi.model", "nandi.research.model", "nandi.diagnosis.model"];

export const laneOf = (s: Span): Lane | null =>
  s.name === "stt" ? "hear" : s.name === "tts" ? "speak" : s.name === "nandi.tool" ? "act"
    : [...MODEL_SPANS, "nandi.memory.recall"].includes(s.name) ? "think" : null;

/** The same rules as nandi/dashboard/data.py `annotate`, rerun on the client because streamed
 * spans arrive one by one: which speech was said to Nandi, which speech answers which turn. */
function annotate(spans: Span[]): void {
  const turnSpans = new Map(spans.filter(s => s.name === "turn").map(s => [s.id, s]));
  for (const s of spans) {
    if (s.name !== "stt") continue;
    const text = String(s.attrs.transcript || "").toLowerCase();
    const parent = s.parent ? turnSpans.get(s.parent) : undefined;
    const waiting = parent !== undefined && parent.attrs["turn.number"] === 1;
    s.addressed = !waiting || text.includes("nandi");
  }
  const tts = spans.filter(s => s.name === "tts");
  for (const s of tts) {
    s.reply_to = null;
    if (String(s.attrs.text || "").trim().replace(/\?$/, "") === "Yes") s.wake_ack = true;
  }
  for (const t of spans.filter(s => s.name === "nandi.turn").sort((a, b) => a.start - b.start)) {
    const tEnd = t.dur == null ? Infinity : t.start + t.dur / 1000;
    for (const s of tts) {
      if (s.reply_to == null && !s.wake_ack && t.start <= s.start && s.start <= tEnd + 3) {
        s.reply_to = t.trace;
        break;
      }
    }
  }
}

let cached: Model | null = null;

export function model(): Model {
  if (cached && cached.version === store.version) return cached;
  const raw = [...store.spans.values(), ...store.liveRunning()];
  annotate(raw);
  const spans = raw
    .map(s => ({ ...s, end: s.running || s.dur == null ? Infinity : s.start + s.dur / 1000 }))
    .sort((a, b) => a.start - b.start);
  const turns = spans.filter(s => s.name === "nandi.turn");
  const turnTraces = new Set(turns.map(t => t.trace));
  const segs: Seg[] = spans.filter(s => laneOf(s)).map(s => ({
    ...s, lane: laneOf(s)!, bg: laneOf(s) === "think" && !turnTraces.has(s.trace), track: 0,
  }));
  const tracks = {} as Record<Lane, number>;
  for (const lane of LANES) {          // overlapping work in a lane gets its own track
    const ends: number[] = [];
    for (const s of segs.filter(x => x.lane === lane)) {
      let k = ends.findIndex(e => e <= s.start + 0.05);
      if (k < 0) { k = ends.length; ends.push(0); }
      ends[k] = s.end;
      s.track = k;
    }
    tracks[lane] = Math.max(1, ends.length);
  }
  const modelCalls = spans.filter(s => MODEL_SPANS.includes(s.name));
  const stts = spans.filter(s => s.name === "stt" && s.addressed);
  const requestOf = (t: Span & { end: number }) =>
    stts.filter(s => s.end <= t.start + 1.5 && s.end >= t.start - 20 && !/^nandi\.?$/i.test(String(s.attrs.transcript || "").trim())).pop();
  const replyOf = (t: Span) => spans.find(s => s.name === "tts" && s.reply_to === t.trace);
  const byTrace = new Map<string, (Span & { end: number })[]>();
  for (const s of spans) {
    if (s.name === "nandi.turn") continue;
    const list = byTrace.get(s.trace);
    if (list) list.push(s); else byTrace.set(s.trace, [s]);
  }
  const kidsOf = (trace: string) => byTrace.get(trace) || [];
  const reqTurn = new Map<string, string>();
  for (const t of turns) { const r = requestOf(t); if (r) reqTurn.set(r.id, t.trace); }
  const turnOf = (s: Span) => (turnTraces.has(s.trace) ? s.trace : reqTurn.get(s.id) || s.reply_to || null);
  const moments = [...new Set([
    ...turns.flatMap(t => [t.start, ...(t.ok || !isFinite(t.end) ? [] : [t.end])]),
    ...spans.filter(s => ["nandi.tool", "nandi.research", "nandi.health"].includes(s.name)).map(s => s.start),
    ...store.events.map(e => e.ts),
  ])].sort((a, b) => a - b);
  const checks = [...new Set(store.health.map(h => h.name))].sort((a, b) => order(a) - order(b));
  cached = { version: store.version, spans, turns, turnTraces, segs, tracks, modelCalls, checks,
    turnOf, requestOf, replyOf, kidsOf, moments };
  return cached;
}

const ORDER = ["ollama", "database", "disk", "components", "mcp", "config", "latency", "turn_errors"];
const order = (c: string) => (ORDER.indexOf(c) + 1) || 99;

/** What the person said to start a turn: the speech before it, else the request kept on the turn. */
export function requestText(t: Span & { end: number }): string | undefined {
  return model().requestOf(t)?.attrs.transcript ?? t.attrs["nandi.request"];
}

export interface HealthAt { status: string; detail: string; ts?: number }

/** Each check's status at time `t`: its last result, or Unknown when none is newer than two intervals. */
export function healthAt(t: number): Record<string, HealthAt> {
  const out: Record<string, HealthAt> = {};
  const last = new Map<string, Health>();
  for (const h of store.health) if (h.ts <= t) last.set(h.name, h);
  for (const name of model().checks) {
    const l = last.get(name);
    if (!l) { out[name] = { status: "unknown", detail: "No check has run yet in this window." }; continue; }
    const stale = t - l.ts > 2 * store.intervalSecs;
    out[name] = { status: stale ? "unknown" : String(l.status).toLowerCase(), detail: stale ? `Last result is ${Math.round((t - l.ts) / 60)} min old: ${l.detail}` : l.detail, ts: l.ts };
  }
  return out;
}

/** Stretches where Ollama's check was failing, with when it came back. */
export function ollamaOutages(hi: number): { from: number; to: number; open: boolean; logBack?: number }[] {
  const out: { from: number; to: number; open: boolean; logBack?: number }[] = [];
  let cur: { from: number; to: number; open: boolean; logBack?: number } | null = null;
  for (const h of store.health.filter(x => x.name === "ollama")) {
    const bad = String(h.status).toLowerCase() !== "ok";
    if (bad && !cur) cur = { from: h.ts, to: hi, open: true };
    else if (!bad && cur) { cur.to = h.ts; cur.open = false; out.push(cur); cur = null; }
  }
  if (cur) out.push(cur);
  for (const o of out) o.logBack = store.logs.find(l => /Ollama is up/.test(l.msg) && l.ts > o.from - 60 && l.ts <= o.to)?.ts;
  return out;
}

export function mergeIv(ivs: [number, number][]): [number, number][] {
  const merged: [number, number][] = [];
  for (const iv of [...ivs].sort((a, b) => a[0] - b[0])) {
    const l = merged[merged.length - 1];
    if (l && iv[0] <= l[1]) l[1] = Math.max(l[1], iv[1]);
    else if (iv[1] > iv[0]) merged.push([iv[0], iv[1]]);
  }
  return merged;
}

/** Stretches where a turn's model call and a background model call were on Ollama at once. */
export function contention(t: number, lo: number, hi: number): [number, number][] {
  const m = model();
  const fg = m.modelCalls.filter(s => s.name === "nandi.model" && s.start < hi);
  const bg = m.modelCalls.filter(s => s.name !== "nandi.model" && s.start < hi);
  const out: [number, number][] = [];
  for (const a of fg) for (const b of bg) {
    const s = Math.max(a.start, b.start, lo), e = Math.min(a.end, b.end, t, hi);
    if (e > s) out.push([s, e]);
  }
  return mergeIv(out);
}

/** Duration of a span as of `t` (a running one counts up). */
export const durAt = (s: Span & { end: number }, t: number): number =>
  isFinite(s.end) ? (s.dur ?? 0) : Math.max(0, (t - s.start) * 1000);

/** The model names seen in the window: the one turns use, and the one background jobs use. */
export function modelNames(): { fg: string | null; bg: string | null } {
  const m = model();
  const last = (f: (s: Span) => boolean) => [...m.modelCalls].reverse().find(f)?.attrs["nandi.model"] ?? null;
  return { fg: last(s => s.name === "nandi.model" && !s.attrs["nandi.heavy"]), bg: last(s => s.name !== "nandi.model" || !!s.attrs["nandi.heavy"]) };
}

/** The diagnosis Nandi wrote about a failed turn, if any (its evidence names the trace). */
export function diagnosisFor(trace: string): Diagnosis | undefined {
  return store.diagnoses.find(d => {
    const spans = d.evidence?.error_spans;
    return Array.isArray(spans) && spans.some((s: any) => s.trace_id === trace);
  });
}

/** The request as shown to the person: the quoted words, or a plain note when they weren't kept
 * (a typed or API request from before `[dashboard] keep_request_text`, or with it turned off). */
export function said(t: Span & { end: number }): string {
  const text = requestText(t);
  if (text && String(text).trim()) return `“${String(text).trim()}”`;
  const session = t.attrs["nandi.session"];
  return session && session !== "default" ? `A request from ${session}, words not kept` : "A request whose words weren't kept";
}
