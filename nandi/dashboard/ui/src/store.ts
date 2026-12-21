// The live store: one window of telemetry loaded from /api/window, kept current by the
// /api/stream Server-Sent Events. Views never fetch the window themselves; they read `store`
// and re-render when `onChange` fires.

import { api, SignedOut } from "./util";

export interface Span {
  trace: string;
  id: string;
  parent: string | null;
  name: string;
  service: string;
  start: number;
  dur: number | null;          // ms; null while running
  ok: boolean;
  error: string | null;
  attrs: Record<string, any>;
  running?: boolean;
  process?: number | null;      // running spans: the process that started it
  addressed?: boolean;          // stt: said to Nandi, not only overheard
  reply_to?: string | null;     // tts: the turn it answers
  wake_ack?: boolean;           // tts: the "Yes" after the wake word
}
export interface Health { ts: number; name: string; status: string; detail: string; ms: number | null }
export interface Log { id: number; ts: number; level: string; logger: string; msg: string; trace: string | null; exc: string | null; service?: string; span?: string | null }
export interface NEvent { id: number; ts: number; kind: string; service: string; trace: string | null; span: string | null; name: string; status: string | null; summary: string | null; details: any }
export interface Proc { id: number; pid: number; service: string; command: string; version: string; started: number; heartbeat: number; heartbeat_secs: number; owner: boolean; dropped: number; stopped: number | null; state: "running" | "not responding" | "stopped" }
export interface Diagnosis { id: number; ts: number; trigger: string; source: string; summary: string; cause: string; confidence: string; fix_steps: string[] | string; model: string | null; evidence: any; status: string }
export interface Audit { ts: number; session: string; tool: string; action: string; status: string; ok: number; message: string }

interface WindowPayload {
  window: { start: number; end: number };
  now: number;
  store: string;
  store_error?: string;
  spans: Span[];
  running: Span[];
  health: Health[];
  logs: Log[];
  audit: Audit[];
  events: NEvent[];
  diagnoses: Diagnosis[];
  processes: Proc[];
  schema: number;
  cursor: string;
  interval_secs: number;
}
interface Batch { spans: Span[]; starts: Span[]; events: NEvent[]; health: Health[]; logs: Log[]; processes: Proc[]; store?: string }

export type Link = "connecting" | "live" | "reconnecting" | "polling" | "signed-out";

const LOG_CAP = 3000;

class Store {
  minutes = 15;
  /** Start of the loaded window; its end is always "now" (the window slides). */
  lo = 0;
  spans = new Map<string, Span>();       // finished spans, by trace/id
  running = new Map<string, Span>();     // started, not finished
  health: Health[] = [];
  logs: Log[] = [];
  events: NEvent[] = [];
  processes: Proc[] = [];
  diagnoses: Diagnosis[] = [];
  audit: Audit[] = [];
  storeState = "ok";
  storeError = "";
  schema = 0;
  intervalSecs = 300;
  link: Link = "connecting";
  /** Server clock minus this browser's clock, in seconds. */
  skew = 0;
  /** Bumped on every change, so derived data can be cached per version. */
  version = 0;
  loaded = false;
  lastUpdate = 0;

  private es: EventSource | null = null;
  private cursor = "";
  private poll: number | undefined;
  private listeners = new Set<() => void>();
  private loadSeq = 0;

  now(): number { return Date.now() / 1000 + this.skew; }

  onChange(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }
  private changed(): void {
    this.version++;
    this.lastUpdate = this.now();
    for (const fn of this.listeners) fn();
  }

  /** Load the last `minutes` and follow it live. */
  async load(minutes = this.minutes): Promise<void> {
    const seq = ++this.loadSeq;
    this.minutes = minutes;
    this.closeStream();
    const w = await api<WindowPayload>(`/api/window?minutes=${minutes}`);
    if (seq !== this.loadSeq) return;           // a newer load started meanwhile
    this.skew = w.now - Date.now() / 1000;
    this.lo = w.window.start;
    this.spans.clear();
    this.running.clear();
    for (const s of w.spans) this.spans.set(key(s), s);
    for (const s of w.running) this.running.set(key(s), s);
    this.health = w.health;
    this.logs = w.logs;
    this.events = w.events;
    this.processes = w.processes;
    this.diagnoses = w.diagnoses;
    this.audit = w.audit;
    this.storeState = w.store;
    this.storeError = w.store_error || "";
    this.schema = w.schema;
    this.intervalSecs = w.interval_secs || 300;
    this.cursor = w.cursor;
    this.loaded = true;
    this.changed();
    this.openStream();
  }

  private openStream(): void {
    if (typeof EventSource === "undefined") return this.startPolling();
    this.link = "connecting";
    const es = new EventSource(`/api/stream?cursor=${encodeURIComponent(this.cursor)}`);
    this.es = es;
    let failures = 0;
    es.addEventListener("open", () => { failures = 0; this.setLink("live"); });
    es.addEventListener("update", e => {
      const m = e as MessageEvent;
      if (m.lastEventId) this.cursor = m.lastEventId;
      this.merge(JSON.parse(m.data) as Batch);
    });
    es.addEventListener("pulse", e => {
      const p = JSON.parse((e as MessageEvent).data) as { now: number; store: string; processes: Proc[] };
      this.skew = p.now - Date.now() / 1000;
      const nextProcs = p.processes || [];
      const nextStore = p.store || this.storeState;
      const procSig = (ps: Proc[]) => ps.map(x => `${x.id}:${x.state}:${x.dropped}:${x.owner ? 1 : 0}`).join("|");
      const diff = nextStore !== this.storeState || procSig(nextProcs) !== procSig(this.processes);
      this.processes = nextProcs;
      this.storeState = nextStore;
      this.lastUpdate = this.now();
      if (diff) this.changed();
    });
    es.addEventListener("error", () => {
      // EventSource retries by itself (sending Last-Event-ID). After repeated failures the
      // server is likely gone or this browser signed out: fall back to reloading the window.
      failures++;
      if (es.readyState === EventSource.CLOSED || failures >= 4) {
        this.closeStream();
        this.startPolling();
      } else {
        this.setLink("reconnecting");
      }
    });
  }

  private closeStream(): void {
    this.es?.close();
    this.es = null;
    if (this.poll !== undefined) { clearInterval(this.poll); this.poll = undefined; }
  }

  /** Without a stream: reload the window every 15 s, and say the view isn't live. */
  private startPolling(): void {
    this.setLink("polling");
    if (this.poll !== undefined) return;
    this.poll = window.setInterval(() => {
      this.load(this.minutes).catch(err => this.failed(err));
    }, 15000);
  }

  failed(err: unknown): void {
    if (err instanceof SignedOut) {
      this.closeStream();
      this.setLink("signed-out");
      return;
    }
    this.startPolling();
  }

  private setLink(l: Link): void {
    if (this.link === l) return;
    this.link = l;
    this.changed();
  }

  private merge(b: Batch): void {
    for (const s of b.starts || []) {
      const k = key(s);
      if (!this.spans.has(k)) this.running.set(k, s);
    }
    for (const s of b.spans || []) {
      const k = key(s);
      this.running.delete(k);
      this.spans.set(k, s);
    }
    this.health.push(...(b.health || []));
    this.events.push(...(b.events || []));
    this.logs.push(...(b.logs || []));
    if (this.logs.length > LOG_CAP) this.logs.splice(0, this.logs.length - LOG_CAP);
    if (b.processes) this.processes = b.processes;
    if (b.store) this.storeState = b.store;
    this.slide();
    this.changed();
  }

  /** Keep the window at `minutes`: drop what scrolled out of it. */
  private slide(): void {
    const lo = this.now() - this.minutes * 60;
    this.lo = lo;
    for (const [k, s] of this.spans) if (s.start + (s.dur || 0) / 1000 < lo) this.spans.delete(k);
    // Drop orphaned running spans older than 1 hour (or from stopped processes).
    const runLo = this.now() - 3600;
    const alive = new Set(this.processes.filter(p => p.state === "running").map(p => p.id));
    for (const [k, s] of this.running) {
      if (s.start < runLo || (s.process != null && !alive.has(s.process))) this.running.delete(k);
    }
    const hLo = lo - 2 * this.intervalSecs - 30;
    if (this.health.length && this.health[0].ts < hLo) this.health = this.health.filter(h => h.ts >= hLo);
    if (this.events.length && this.events[0].ts < lo) this.events = this.events.filter(e => e.ts >= lo);
    if (this.logs.length && this.logs[0].ts < lo) this.logs = this.logs.filter(l => l.ts >= lo);
  }

  /** Spans still running in a live process (a process that died mid-span never finishes it). */
  liveRunning(): Span[] {
    const alive = new Set(this.processes.filter(p => p.state === "running").map(p => p.id));
    return [...this.running.values()].filter(s => s.process == null || alive.has(s.process));
  }
}

const key = (s: Span): string => `${s.trace}/${s.id}`;

export const store = new Store();
