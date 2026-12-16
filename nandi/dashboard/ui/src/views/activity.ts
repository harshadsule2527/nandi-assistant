// Activity: the Line (what Nandi heard, thought, did and said, on four lanes), every operation
// in plain words with its steps, who shared Ollama, and time to first word. Ported from the
// approved mockup; this page is where you can look back in time.

import { store } from "../store";
import { model, ollamaOutages, contention, mergeIv, said, modelNames, LATENCY_WARN_MS, type Seg } from "../model";
import { state, bounds, viewRange } from "../state";
import { drawLanes, segTip, type Xr } from "../lanes";
import { operationsAt, turnSteps, stepsHtml, OP_MARK, OP_WORD } from "../ops";
import { $, el, text, esc, fmtT, fmtHM, fmtDur, pill, tidy, defs, niceStep, tipOn, hideTip } from "../util";

let lineXr: Xr | null = null;
let lineBox = { top: 0, bottom: 0 };

// ---------------------------------------------------------------- the Line

export function drawLine(): void {
  const svg = $<SVGSVGElement>("#line");
  if (!svg) return;
  const m = model();
  const w = svg.clientWidth || 1000, top = 50, laneH = 58, gut = 112;
  const [lo, hi] = viewRange();
  const [, HI] = bounds();
  const xr0 = (ts: number) => gut + ((Math.min(hi, Math.max(lo, ts)) - lo) / Math.max(1e-6, hi - lo)) * (w - gut - 12);
  svg.innerHTML = "";
  defs(svg);
  // Lanes first (they size the drawing), then the outage band behind them.
  const back = el("g", {}, svg);
  const xr = drawLanes(svg, { w, lo, hi, now: state.t, gut, top, laneH, labels: true, counts: true, onSolo: drawLine });
  const G = xr.geom!, bottom = G.bottom, H = bottom + 30;
  svg.setAttribute("viewBox", `0 0 ${w} ${H}`);
  svg.style.height = H + "px";
  let labelled = false;
  for (const od of ollamaOutages(HI)) {
    if (od.from > state.t || od.to < lo || od.from > hi) continue;
    let x0 = xr0(od.from);
    const x1 = xr0(Math.min(od.to, state.t));
    const back_ = od.to <= state.t && !od.open;
    el("rect", { x: x0, y: top - 2, width: Math.max(2, x1 - x0), height: bottom - top + 2, fill: "rgba(220,60,61,0.035)" }, back);
    el("rect", { x: x0, y: top - 9, width: Math.max(3, x1 - x0), height: 4, rx: 2, fill: "#dc3c3d", opacity: 0.85 }, back);
    if (labelled) continue;
    labelled = true;
    const lab = el("g", {}, back);
    x0 = Math.max(gut, Math.min(x0, w - 250));
    const words = `Ollama check failing${back_ ? ` until ${fmtT(od.to)}` : ""}`;
    el("rect", { x: x0, y: top - 38, width: words.length * 7 + 40, height: 24, rx: 12, fill: "rgba(220,60,61,0.18)", stroke: "rgba(220,60,61,0.5)" }, lab);
    el("rect", { x: x0 + 10, y: top - 30, width: 8, height: 8, rx: 1.5, fill: "var(--critical)", transform: `rotate(45 ${x0 + 14} ${top - 26})` }, lab);
    text(lab, x0 + 26, top - 21.5, words, { fill: "var(--moon)", "font-size": 12.5 });
    if (od.logBack && od.logBack <= state.t && od.logBack >= lo && od.logBack <= hi) {
      const xl = xr(od.logBack);
      el("line", { x1: xl, x2: xl, y1: top - 4, y2: bottom, stroke: "var(--moon)", "stroke-dasharray": "3 4", "stroke-opacity": 0.55 }, svg);
      text(svg, xl + 6, bottom - 6, `Log: Ollama answered at ${fmtT(od.logBack)}`, { fill: "var(--haze)", "font-size": 11.5 });
    }
  }
  const xe = xr(state.t);
  if (!state.live) el("rect", { x: xe, y: top - 44, width: Math.max(0, w - xe), height: bottom - top + 48, fill: "url(#future)" }, svg);
  const busy = m.spans.some(s => ["nandi.turn", "nandi.research", "tts", "nandi.tool"].includes(s.name) && s.start <= state.t && s.end > state.t);
  if (busy) el("rect", { x: xe - 8, y: top - 4, width: 16, height: bottom - top + 4, rx: 8, fill: "rgba(233,236,248,0.10)" }, svg);
  el("line", { x1: xe, x2: xe, y1: top - 8, y2: bottom, stroke: "url(#edge)", "stroke-width": 2 }, svg);
  const tag = el("g", {}, svg), tw = state.live ? 112 : 78, tx = Math.min(w - tw - 4, Math.max(gut, xe - tw / 2));
  el("rect", { x: tx, y: 2, width: tw, height: 24, rx: 12, fill: "var(--moon)" }, tag);
  text(tag, tx + tw / 2, 19, state.live ? `Now ${fmtT(state.t)}` : fmtT(state.t), { "text-anchor": "middle", fill: "#0F1628", "font-family": "Bahnschrift, sans-serif", "font-size": 14, "font-weight": 600 });
  const shown = m.segs.some(s => s.start <= state.t && s.end >= lo && s.start <= hi);
  if (!shown) {
    const mins = Math.round((hi - lo) / 60);
    text(svg, gut + (w - gut) / 2, top + (bottom - top) / 2, `Nothing happened in these ${mins} minutes.`, { "text-anchor": "middle", fill: "var(--haze)", "font-size": 15, "font-family": "Bahnschrift, sans-serif" });
    text(svg, gut + (w - gut) / 2, top + (bottom - top) / 2 + 22, store.minutes < 1440 ? "Pick a longer window at the top to look further back." : "Nandi wasn't used in the last day.", { "text-anchor": "middle", fill: "var(--faint)", "font-size": 13 });
  }
  el("g", { id: "line-over", "pointer-events": "none" }, svg);
  lineXr = xr;
  lineBox = { top, bottom };
  drawOverlay();
  if (state.first) {
    state.first = false;
    if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
      svg.animate?.([{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0 0 0 0)" }], { duration: 900, easing: "cubic-bezier(.2,.7,.2,1)" });
  }
}

/** The hover guide and the drag-to-zoom box: their own layer, so moving the mouse never redraws the lanes. */
function drawOverlay(): void {
  const g = $<SVGGElement>("#line-over");
  if (!g || !lineXr) return;
  g.innerHTML = "";
  const xr = lineXr, { top, bottom } = lineBox, [lo, hi] = viewRange();
  if (state.brush) {
    const [a, b] = state.brush, x0 = xr(Math.min(a, b)), x1 = xr(Math.max(a, b));
    el("rect", { x: x0, y: top - 8, width: Math.max(1, x1 - x0), height: bottom - top + 8, rx: 8, fill: "rgba(90,168,255,0.12)", stroke: "rgba(90,168,255,0.7)" }, g);
    const lab = `${fmtDur(Math.abs(b - a) * 1000)}, release to zoom in`;
    el("rect", { x: x0, y: bottom + 6, width: lab.length * 6.4 + 18, height: 22, rx: 11, fill: "#5aa8ff" }, g);
    text(g, x0 + 9, bottom + 21, lab, { fill: "#0F1628", "font-size": 12, "font-weight": 600 });
  } else if (state.hover != null && state.hover >= lo && state.hover <= hi) {
    const xh = xr(state.hover);
    el("line", { x1: xh, x2: xh, y1: top - 8, y2: bottom, stroke: "rgba(233,236,248,0.45)", "stroke-dasharray": "3 3" }, g);
    const vbw = +($<SVGSVGElement>("#line")!.getAttribute("viewBox") || "0 0 1000").split(" ")[2];
    const lx = Math.min(Math.max(xh, 150), vbw - 36);
    el("rect", { x: lx - 32, y: bottom + 6, width: 64, height: 21, rx: 10.5, fill: "#2A3558", stroke: "rgba(233,236,248,0.25)" }, g);
    text(g, lx, bottom + 20.5, fmtT(state.hover), { "text-anchor": "middle", fill: "var(--moon)", "font-size": 12, "font-family": "Bahnschrift, sans-serif" });
  }
}

export function syncZoom(): void {
  const z = $("#zoom");
  if (!z) return;
  for (const b of z.querySelectorAll<HTMLButtonElement>("button")) b.setAttribute("aria-pressed", String(!state.range && +b.dataset.v! === state.zoom));
  $("#zoom-reset")!.hidden = !state.range;
}

// ---------------------------------------------------------------- linked highlight

export function setHL(tr: string | null): void {
  if (state.hl === tr) return;
  state.hl = tr;
  applyHL();
}
export function applyHL(): void {
  for (const id of ["#line", "#occ", "#ops", "#fw-box"]) {
    const root = $(id);
    if (!root) continue;
    root.classList.toggle("hl-on", !!state.hl);
    for (const e of root.querySelectorAll<HTMLElement>("[data-trace]")) e.classList.toggle("lit", e.dataset.trace === state.hl);
  }
}

// ---------------------------------------------------------------- vitals


// ---------------------------------------------------------------- who is using Ollama

function drawOccupancy(): void {
  const svg = $<SVGSVGElement>("#occ");
  if (!svg) return;
  const m = model(), names = modelNames();
  const w = svg.clientWidth || 600, gut = 150, rowH = 46, top = 6;
  const rows = [
    { name: "Your turns", sub: names.fg || "no call in this window", test: (s: Seg | typeof m.modelCalls[0]) => s.name === "nandi.model", bg: false },
    { name: "Background jobs", sub: names.bg || "no call in this window", test: (s: Seg | typeof m.modelCalls[0]) => s.name !== "nandi.model", bg: true },
  ];
  const [lo, hi] = viewRange();
  const H = top + rows.length * rowH + 22;
  svg.setAttribute("viewBox", `0 0 ${w} ${H}`);
  svg.setAttribute("height", String(H));
  svg.innerHTML = "";
  defs(svg);
  const xr = (ts: number) => gut + ((Math.min(hi, Math.max(lo, ts)) - lo) / Math.max(1e-6, hi - lo)) * (w - gut - 8);
  for (const [s, e] of contention(state.t, lo, hi))
    el("rect", { x: xr(s), y: top, width: Math.max(2, xr(e) - xr(s)), height: rows.length * rowH, fill: "rgba(251,179,21,0.13)", stroke: "rgba(251,179,21,0.4)", rx: 8 }, svg);
  rows.forEach((r, i) => {
    const y = top + i * rowH;
    text(svg, 0, y + 22, r.name, { fill: "var(--moon)", "font-size": 13.5, "font-family": "Bahnschrift, sans-serif" });
    text(svg, 0, y + 38, r.sub.length > 22 ? r.sub.slice(0, 21) + "…" : r.sub, { fill: "var(--haze)", "font-size": 11.5 });
    el("rect", { x: gut, y: y + 13, width: w - gut - 8, height: 22, rx: 11, fill: "rgba(255,255,255,0.035)" }, svg);
    for (const s of m.modelCalls.filter(r.test)) {
      if (s.start > state.t || s.end < lo || s.start > hi) continue;
      const x0 = xr(s.start), x1 = Math.max(x0 + 5, xr(Math.min(s.end, state.t)));
      const bg = r.bg || !!s.attrs["nandi.heavy"];
      const g = el("g", { class: "seg", "data-trace": s.trace }, svg);
      el("rect", { x: x0, y: y + 13, width: x1 - x0, height: 22, rx: 11, fill: bg ? "url(#hatch)" : "url(#g-think)", stroke: bg ? "#338ced" : null, "stroke-opacity": 0.6 }, g);
      const seg = m.segs.find(x => x.id === s.id && x.trace === s.trace);
      if (seg) tipOn(g, () => segTip(seg, state.t));
      g.addEventListener("click", () => { if (m.turnTraces.has(s.trace)) location.hash = `#/trace/${s.trace}`; });
    }
  });
  const step = niceStep(hi - lo, w - gut - 8);
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) text(svg, xr(t), H - 3, step < 60 ? fmtT(t) : fmtHM(t), { class: "tick", "text-anchor": "middle" });
  const xe = xr(state.t);
  el("line", { x1: xe, x2: xe, y1: top, y2: top + rows.length * rowH, stroke: "var(--moon)", "stroke-width": 1.5, "stroke-opacity": 0.8 }, svg);
  const [LO] = bounds();
  const all = contention(state.t, LO, state.t);
  const shared = all.reduce((a, [s, e]) => a + (e - s), 0);
  // Seconds of shared time in which one of your turns was still waiting for its first word (a union).
  const waits = mergeIv(m.modelCalls.filter(s => s.name === "nandi.model" && s.start <= state.t)
    .map(c => [c.start, Math.min(state.t, c.start + (c.attrs["nandi.first_chunk_ms"] || 0) / 1000)] as [number, number]));
  let waited = 0;
  for (const [ws, we] of waits) for (const [s, e] of all) waited += Math.max(0, Math.min(we, e) - Math.max(ws, s));
  const note = shared > 0
    ? `${pill("warn", "Shared")}<span>Your turns and a background job were on Ollama together for <b>${fmtDur(shared * 1000)}</b>. For <b>${fmtDur(waited * 1000)}</b> of that, one of your turns was still waiting for its first word.</span>`
    : m.modelCalls.length ? "<span>Only one kind of work has used Ollama at a time in this window.</span>" : "<span>No model call in this window.</span>";
  const box = $("#occ-note")!;
  if (box.innerHTML !== note) box.innerHTML = note;
}

// ---------------------------------------------------------------- time to first word

function renderFirstWord(): void {
  const m = model();
  const calls = m.modelCalls.filter(s => s.name === "nandi.model" && s.attrs["nandi.first_chunk_ms"] != null
    && s.start + s.attrs["nandi.first_chunk_ms"] / 1000 <= state.t).slice(-8);
  const box = $("#fw-box")!, key = calls.map(c => c.id).join();
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  if (!calls.length) { box.innerHTML = `<p class="quiet">No model call has written its first word in this window.</p>`; return; }
  const max = Math.max(LATENCY_WARN_MS * 1.2, ...calls.map(c => c.attrs["nandi.first_chunk_ms"]));
  box.innerHTML = tidy(`<div style="display:grid;gap:12px">${calls.reverse().map(c => {
    const v = c.attrs["nandi.first_chunk_ms"], slow = v > LATENCY_WARN_MS;
    const t = m.turns.find(x => x.trace === c.trace);
    return `<a href="#/trace/${esc(c.trace)}" data-trace="${esc(c.trace)}" style="display:grid;gap:5px">
      <div style="display:flex;justify-content:space-between;gap:10px;font-size:13px"><span style="color:var(--haze);white-space:nowrap;overflow:hidden;text-overflow:ellipsis"><span class="num">${fmtT(c.start)}</span>&nbsp; ${esc(t ? said(t) : `${c.attrs["nandi.model"]}, outside a turn`)}</span><span class="num" style="font-size:16px;color:${slow ? "#ffb08a" : "var(--moon)"}">${fmtDur(v)}</span></div>
      <div style="position:relative;height:10px;border-radius:5px;background:rgba(255,255,255,0.05)">
        <div style="position:absolute;top:0;bottom:0;left:0;width:${(v / max) * 100}%;border-radius:5px;background:${slow ? "#f18a59" : "#5aa8ff"}"></div>
        <div style="position:absolute;top:-4px;bottom:-4px;left:${(LATENCY_WARN_MS / max) * 100}%;width:2px;background:var(--warning);border-radius:1px"></div>
      </div></a>`;
  }).join("")}</div>
  <p class="hint" style="margin-top:14px"><span style="display:inline-block;width:2px;height:11px;background:var(--warning);vertical-align:-1px;margin-right:7px"></span>Slow above ${LATENCY_WARN_MS / 1000} s, the reply-time health check's threshold. The last ${calls.length} calls.</p>`);
}

// ---------------------------------------------------------------- running now

// ---------------------------------------------------------------- operations

const open = new Set<string>();

function renderOps(): void {
  const box = $("#ops");
  if (!box) return;
  const t = state.t, ops = operationsAt(t).slice(0, 150);
  const html = ops.length ? `<ol class="ops">${ops.map(o => {
    const isOpen = open.has(o.key) && o.trace;
    return `<li data-st="${o.status}" data-trace="${esc(o.trace || "")}" class="${isOpen ? "open" : ""}">
      <button type="button" class="op" data-key="${esc(o.key)}" ${o.trace ? `aria-expanded="${!!isOpen}"` : "disabled"}>
        ${OP_MARK[o.status]}<span class="t">${fmtT(o.ts)}</span><span class="what">${o.title}</span>
        <span class="kind">${esc(o.kind)}</span><span class="sr">${OP_WORD[o.status]}</span><span class="d">${o.dur != null ? fmtDur(o.dur) : ""}</span></button>
      ${isOpen ? `<div class="op-body">${o.kind !== "background" && o.kind !== "announcement" && o.kind !== "event" ? stepsHtml(turnSteps(o.trace!, t)) : ""}
        <a class="more" href="#/trace/${esc(o.trace!)}">Technical details: every step, its attributes and log lines</a></div>` : ""}</li>`;
  }).join("")}</ol>` : `<p class="quiet">Nothing happened in the loaded window. Pick a longer window above.</p>`;
  if (box.innerHTML !== html) {
    box.innerHTML = html;
    for (const b of box.querySelectorAll<HTMLButtonElement>("button.op[data-key]")) b.addEventListener("click", () => {
      const k = b.dataset.key!;
      if (open.has(k)) open.delete(k); else open.add(k);
      renderOps();
    });
  }
  $("#ops-count")!.textContent = `${ops.length}${ops.length === 150 ? "+" : ""} since ${fmtHM(bounds()[0])}. Open one to see its steps.`;
}

// ---------------------------------------------------------------- the page

const WINDOWS: [string, number][] = [["15 min", 15], ["1 h", 60], ["6 h", 360], ["24 h", 1440]];

export function renderActivityShell(view: HTMLElement, onChange: () => void, setWindow: (m: number) => void): void {
  view.innerHTML = `
  <div class="page-head">
    <div><h1>Activity</h1><p>What Nandi heard, thought, did and said. Click the lanes to look at a moment, drag across them to zoom in.</p></div>
    <div class="page-tools">
      <span class="seg-ctl" role="group" aria-label="How far back to load">${WINDOWS.map(([l, v]) => `<button type="button" data-win="${v}" aria-pressed="${v === store.minutes}">${l}</button>`).join("")}</span>
      <button type="button" class="livebtn" id="live"></button>
    </div>
  </div>
  <section class="sect">
    <svg id="line" role="img" aria-label="Four lanes over time: hear, think, act, speak"></svg>
    <div class="line-foot">
      <div class="legend">
        <span class="chip"><i style="background:linear-gradient(#ff8fbd,#ff6fa8)"></i>Said to Nandi</span>
        <span class="chip"><i style="background:rgba(255,111,168,0.2)"></i>Overheard</span>
        <span class="chip"><i style="border:1.5px solid #5aa8ff;background:rgba(90,168,255,0.14)"></i>Waiting for the first word</span>
        <span class="chip"><i style="background:repeating-linear-gradient(45deg,#5aa8ff 0 2px,rgba(90,168,255,0.15) 2px 6px)"></i>Background job</span>
        <span class="chip"><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="2" width="8" height="8" rx="1.5" fill="#ff5a3d" transform="rotate(45 6 6)"/></svg>Failed</span>
      </div>
      <span class="zoomctl"><button type="button" class="linklike" id="zoom-reset" hidden>Reset zoom</button><span class="seg-ctl" role="group" aria-label="Zoom" id="zoom"><button type="button" data-v="120">2 min</button><button type="button" data-v="300">5 min</button><button type="button" data-v="0">Whole window</button></span></span>
    </div>
  </section>
  <div class="act-cols">
    <section class="sect" aria-labelledby="ops-h">
      <h2 id="ops-h">Operations</h2><p class="hint" id="ops-count"></p>
      <div id="ops"></div>
    </section>
    <div>
      <section class="sect" aria-labelledby="occ-h">
        <h2 id="occ-h">Sharing Ollama</h2><p class="hint">One GPU, two kinds of work. Amber is where they overlapped.</p>
        <svg id="occ"></svg><p class="occ-note" id="occ-note"></p>
      </section>
      <section class="sect" aria-labelledby="fw-h">
        <h2 id="fw-h">Time to first word</h2><p class="hint">Each model call for one of your requests</p>
        <div id="fw-box"></div>
      </section>
    </div>
  </div>`;
  for (const b of view.querySelectorAll<HTMLButtonElement>("[data-win]")) b.addEventListener("click", () => {
    for (const x of view.querySelectorAll<HTMLButtonElement>("[data-win]")) x.setAttribute("aria-pressed", String(x === b));
    setWindow(+b.dataset.win!);
  });
  $("#live")!.addEventListener("click", () => { state.live = true; state.range = null; syncZoom(); onChange(); });
  const line = $<SVGSVGElement>("#line")!;
  const tsAt = (e: PointerEvent): number | null => {
    const r = line.getBoundingClientRect(), w = line.clientWidth, gut = 112, px = (e.clientX - r.left) * (w / r.width);
    if (px < gut) return null;
    const [lo, hi] = viewRange();
    return Math.min(hi, Math.max(lo, lo + ((px - gut) / (w - gut - 12)) * (hi - lo)));
  };
  let down: { ts: number; x: number } | null = null;
  line.addEventListener("pointerdown", e => {
    if ((e.target as Element).closest(".seg, .lane-hit")) return;
    const ts = tsAt(e);
    if (ts == null) return;
    down = { ts, x: e.clientX };
    line.setPointerCapture(e.pointerId);
  });
  line.addEventListener("pointermove", e => {
    const ts = tsAt(e);
    if (down && Math.abs(e.clientX - down.x) > 6) { state.brush = [down.ts, ts ?? down.ts]; hideTip(); }
    state.hover = ts;
    drawOverlay();
  });
  line.addEventListener("pointerleave", () => { state.hover = null; drawOverlay(); });
  line.addEventListener("pointerup", e => {
    if (!down) return;
    const b = state.brush;
    if (b && Math.abs(b[1] - b[0]) >= 3) { state.range = [Math.min(...b), Math.max(...b)]; syncZoom(); }
    else if (!b) { state.live = false; state.t = tsAt(e) ?? down.ts; }
    state.brush = null;
    down = null;
    onChange();
  });
  for (const b of $("#zoom")!.querySelectorAll<HTMLButtonElement>("button"))
    b.addEventListener("click", () => { state.zoom = +b.dataset.v!; state.range = null; syncZoom(); onChange(); });
  $("#zoom-reset")!.addEventListener("click", () => { state.range = null; syncZoom(); onChange(); });
  state.first = true;
  syncZoom();
}

export function tickActivity(): void {
  const live = $("#live");
  if (live) {
    live.setAttribute("aria-pressed", String(state.live));
    live.innerHTML = state.live ? `<span class="rec"></span>Live, ${fmtT(state.t)}` : `Looking at ${fmtT(state.t)}. Back to live`;
  }
  drawLine();
  drawOccupancy();
  renderFirstWord();
  renderOps();
  applyHL();
}
