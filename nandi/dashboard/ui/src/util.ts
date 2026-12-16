// Small helpers shared by every view: DOM and SVG building, formatting, status marks, the tooltip.

export const NS = "http://www.w3.org/2000/svg";

export function $<T extends Element = HTMLElement>(sel: string, root: ParentNode = document): T | null {
  return root.querySelector<T>(sel);
}

/** Escape text for HTML (every value from the store goes through this before innerHTML). */
export const esc = (s: unknown): string =>
  String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);

type Attrs = Record<string, string | number | boolean | null | undefined>;

/** Create an SVG element with attributes (null / undefined skipped), appended to `parent`. */
export function el(name: string, attrs: Attrs = {}, parent?: Element): SVGElement {
  const n = document.createElementNS(NS, name) as SVGElement;
  for (const [k, v] of Object.entries(attrs)) if (v != null) n.setAttribute(k, String(v));
  if (parent) parent.appendChild(n);
  return n;
}

export function text(parent: Element, x: number, y: number, str: string, attrs: Attrs = {}): SVGElement {
  const t = el("text", { x, y, ...attrs }, parent);
  t.textContent = str;
  return t;
}

/** Cut a label to roughly fit `px` pixels at font size `size`. */
export function fit(str: string, px: number, size = 11.5): string {
  const max = Math.floor(px / (size * 0.55));
  return str.length > max ? str.slice(0, Math.max(1, max - 1)) + "…" : str;
}

/** A tick step (seconds) that keeps ticks at least `minGap` pixels apart. */
export const niceStep = (span: number, px: number, minGap = 84): number =>
  [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600].find(st => (st / span) * px >= minGap) || 43200;

export function arc(cx: number, cy: number, r: number, a0: number, a1: number): string {
  const p = (a: number) => [cx + r * Math.cos(a), cy + r * Math.sin(a)];
  const [x0, y0] = p(a0), [x1, y1] = p(a1);
  return `M${x0} ${y0} A${r} ${r} 0 ${a1 - a0 > Math.PI ? 1 : 0} 1 ${x1} ${y1}`;
}

// ---------------------------------------------------------------- formatting

export const fmtT = (ts: number): string => new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false });
export const fmtHM = (ts: number): string =>
  new Date(ts * 1000).toLocaleTimeString("en-GB", { hour12: false, hour: "2-digit", minute: "2-digit" });
export const fmtDay = (ts: number): string =>
  new Date(ts * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" });

/** A time with the day added when it isn't today. */
export function fmtWhen(ts: number, now: number): string {
  const d = new Date(ts * 1000), n = new Date(now * 1000);
  return d.toDateString() === n.toDateString() ? fmtT(ts) : `${fmtDay(ts)}, ${fmtHM(ts)}`;
}

export function fmtDur(ms: number | null | undefined): string {
  if (ms == null || !isFinite(ms)) return "–";
  if (ms < 1000) return `${Math.max(1, Math.round(ms))} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s`;
  const h = Math.floor(s / 3600);
  return h < 48 ? `${h} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")} min` : `${Math.round(h / 24)} days`;
}

/** "4 min ago", from seconds. */
export function fmtAgo(secs: number): string {
  if (secs < 5) return "just now";
  if (secs < 60) return `${Math.round(secs)} s ago`;
  if (secs < 3600) return `${Math.round(secs / 60)} min ago`;
  if (secs < 172800) return `${Math.round(secs / 3600)} h ago`;
  return `${Math.round(secs / 86400)} days ago`;
}

export const pct = (v: number | null | undefined): string => (v == null ? "–" : `${Math.round(v * 1000) / 10}%`);

export const quote = (t: unknown): string => `“${String(t ?? "…").trim() || "…"}”`;
/** Move a sentence's full stop outside a closing quote that already ends in punctuation. */
export const tidy = (html: string): string => html.replace(/([?!.])”([.,])/g, "$1”");
export const errWords = (e: unknown): string => {
  const m = String(e || "failed").replace(/:\s*$/, "");
  return m === "TurnInterrupted" ? "interrupted" : m;
};

// ---------------------------------------------------------------- status marks: icon + word, never colour alone

export type StatusKey = "ok" | "done" | "warn" | "fail" | "failed" | "running" | "unknown" | "idle";

export const ST: Record<StatusKey, [string, string, string]> = {
  ok: ["Passing", "var(--good)", '<circle cx="6" cy="6" r="4.5" fill="var(--good)"/>'],
  done: ["Done", "var(--good)", '<path d="M2.2 6.3 L4.8 8.8 L9.8 3.4" fill="none" stroke="var(--good)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'],
  warn: ["Warning", "var(--warning)", '<path d="M6 1.2 L11 10.6 L1 10.6 Z" fill="var(--warning)"/>'],
  fail: ["Failing", "var(--critical)", '<rect x="2" y="2" width="8" height="8" rx="1.5" fill="var(--critical)" transform="rotate(45 6 6)"/>'],
  failed: ["Failed", "var(--critical)", '<path d="M3 3 L9 9 M9 3 L3 9" stroke="var(--critical)" stroke-width="2.2" stroke-linecap="round"/>'],
  running: ["Running", "var(--think)", '<circle cx="6" cy="6" r="4.2" fill="none" stroke="var(--think)" stroke-width="1.8" stroke-dasharray="14 8"><animateTransform attributeName="transform" type="rotate" from="0 6 6" to="360 6 6" dur="1.4s" repeatCount="indefinite"/></circle>'],
  unknown: ["Unknown", "var(--haze)", '<circle cx="6" cy="6" r="4.2" fill="none" stroke="var(--haze)" stroke-width="1.5" stroke-dasharray="2 2"/>'],
  idle: ["Idle", "var(--haze)", '<circle cx="6" cy="6" r="3.2" fill="var(--haze)"/>'],
};

export const pill = (k: StatusKey, word?: string): string =>
  `<span class="pill" style="--c:${ST[k][1]}"><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">${ST[k][2]}</svg>${esc(word || ST[k][0])}</span>`;

/** Health check status ("ok" / "warn" / "fail", any case) to a status key. */
export function healthKey(status: string | null | undefined): StatusKey {
  const s = String(status || "").toLowerCase();
  return s === "ok" ? "ok" : s === "warn" ? "warn" : s === "fail" ? "fail" : "unknown";
}

export const statusHex = (k: StatusKey): string =>
  k === "ok" || k === "done" ? "#0aac23" : k === "fail" || k === "failed" ? "#dc3c3d" : k === "warn" ? "#fbb315" : k === "running" ? "#338ced" : "#9AA3C2";

// ---------------------------------------------------------------- tooltip

let tipEl: HTMLElement | null = null;
export function showTip(e: MouseEvent | PointerEvent, html: string): void {
  tipEl ??= $("#tip");
  if (!tipEl) return;
  tipEl.innerHTML = html;
  tipEl.hidden = false;
  const w = tipEl.offsetWidth, h = tipEl.offsetHeight;
  tipEl.style.left = Math.min(innerWidth - w - 10, e.clientX + 16) + "px";
  tipEl.style.top = (e.clientY + 18 + h > innerHeight ? e.clientY - h - 12 : e.clientY + 18) + "px";
}
export function hideTip(): void {
  tipEl ??= $("#tip");
  if (tipEl) tipEl.hidden = true;
}
/** Give an element a hover tooltip; `html` is computed when the pointer moves. */
export function tipOn(node: Element, html: () => string): void {
  node.addEventListener("mousemove", e => showTip(e as MouseEvent, html()));
  node.addEventListener("mouseleave", hideTip);
}

// ---------------------------------------------------------------- shared SVG defs

export const LANES = ["hear", "think", "act", "speak"] as const;
export type Lane = (typeof LANES)[number];
export const LANE_NAMES: Record<Lane, string> = { hear: "Hear", think: "Think", act: "Act", speak: "Speak" };
export const LANE_HEX: Record<Lane, string> = { hear: "#e24d8b", think: "#338ced", act: "#00a888", speak: "#9887ef" };

/** Gradients and the background-job hatch every drawing uses. */
export function defs(root: Element): void {
  const d = el("defs", {}, root);
  for (const ln of LANES) {
    const g = el("linearGradient", { id: `g-${ln}`, x1: 0, y1: 0, x2: 0, y2: 1 }, d);
    el("stop", { offset: "0", "stop-color": `color-mix(in srgb, ${LANE_HEX[ln]} 78%, white)` }, g);
    el("stop", { offset: "1", "stop-color": LANE_HEX[ln] }, g);
  }
  const p = el("pattern", { id: "hatch", width: 7, height: 7, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, d);
  el("rect", { width: 7, height: 7, fill: "rgba(51,140,237,0.16)" }, p);
  el("line", { x1: 0, y1: 0, x2: 0, y2: 7, stroke: "#338ced", "stroke-width": 2.6, "stroke-opacity": 0.75 }, p);
  const edge = el("linearGradient", { id: "edge", x1: 0, y1: 0, x2: 0, y2: 1 }, d);
  el("stop", { offset: "0", "stop-color": "#fff", "stop-opacity": 1 }, edge);
  el("stop", { offset: "1", "stop-color": "#fff", "stop-opacity": 0.15 }, edge);
  const fut = el("linearGradient", { id: "future", x1: 0, y1: 0, x2: 1, y2: 0 }, d);
  el("stop", { offset: "0", "stop-color": "#1d2744", "stop-opacity": 0.55 }, fut);
  el("stop", { offset: "0.06", "stop-color": "#1d2744", "stop-opacity": 0.9 }, fut);
  el("stop", { offset: "1", "stop-color": "#1d2744", "stop-opacity": 0.94 }, fut);
}

/** Make a table row (or any element) with data-href open its link on click and Enter. */
export function bindRows(root: ParentNode): void {
  for (const r of root.querySelectorAll<HTMLElement>("[data-href]")) {
    r.addEventListener("click", e => {
      if ((e.target as Element).closest("a")) return;
      location.hash = r.dataset.href!;
    });
    r.addEventListener("keydown", e => { if (e.key === "Enter") location.hash = r.dataset.href!; });
  }
}

/** Fetch JSON from the dashboard API; a 401 means the browser isn't signed in. */
export async function api<T>(path: string): Promise<T> {
  const r = await fetch(path, { credentials: "same-origin", headers: { Accept: "application/json" } });
  if (r.status === 401) throw new SignedOut();
  if (!r.ok) throw new Error(`${path}: ${r.status} ${r.statusText}`);
  return (await r.json()) as T;
}
export class SignedOut extends Error {
  constructor() { super("This browser isn't signed in to the dashboard."); }
}
