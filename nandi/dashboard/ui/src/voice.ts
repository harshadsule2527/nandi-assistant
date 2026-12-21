// The voice process's live levels and microphone mute, relayed by the dashboard server
// (/api/voice/stream, about ten updates a second while voice runs). Only what voice reports is
// shown: the mute button never flips on its own, it waits for voice to confirm.

export interface VoiceState {
  available: boolean;
  reason?: string;
  muted?: boolean;
  mic?: number;
  speaker?: number;
  muted_at?: number | null;
  muted_by?: string | null;
  ts?: number;
}

type Listener = (v: VoiceState) => void;

export const voice = {
  state: { available: false, reason: "connecting" } as VoiceState,
  pending: null as boolean | null,     // the mute we asked for, until voice answers
  error: "",
  listeners: [] as Listener[],
  es: null as EventSource | null,
  retryTimer: undefined as number | undefined,

  start(): void {
    if (this.es) return;
    if (this.retryTimer !== undefined) { clearTimeout(this.retryTimer); this.retryTimer = undefined; }
    const es = new EventSource("/api/voice/stream");
    this.es = es;
    es.addEventListener("voice", e => {
      try { this.update(JSON.parse((e as MessageEvent).data)); } catch { /* a garbled message: wait for the next */ }
    });
    es.onerror = () => {
      if (es.readyState === EventSource.CLOSED) {
        es.close();
        if (this.es === es) this.es = null;
        this.update({ available: false, reason: "the dashboard server isn't answering" });
        if (this.retryTimer === undefined) {
          this.retryTimer = window.setTimeout(() => { this.retryTimer = undefined; this.start(); }, 5000);
        }
      } else if (es.readyState !== EventSource.OPEN) {
        this.update({ available: false, reason: "the dashboard server isn't answering" });
      }
    };
  },

  update(v: VoiceState): void {
    this.state = v;
    for (const f of this.listeners) f(v);
  },

  onChange(f: Listener): void { this.listeners.push(f); },

  async setMuted(muted: boolean): Promise<void> {
    if (this.pending != null) return;
    this.pending = muted;
    this.error = "";
    this.update(this.state);
    try {
      const r = await fetch("/api/voice/mute", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-Nandi-Dashboard": "1" },
        body: JSON.stringify({ muted }),
      });
      const body = await r.json().catch(() => ({}));
      if (r.ok) this.state = { available: true, ...body };
      else this.error = String(body.error || body.detail || `the dashboard answered ${r.status}`);
    } catch (err) {
      this.error = `Couldn't reach the dashboard server (${(err as Error).message}).`;
    } finally {
      this.pending = null;
      this.update(this.state);
    }
  },
};
