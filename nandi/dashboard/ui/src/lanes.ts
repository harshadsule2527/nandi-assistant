// The four lanes (hear, think, act, speak), drawn by the Line on Now and by the Score on a turn.

import { model, JOB, said, durAt, type Seg } from "./model";
import { state } from "./state";
import { el, text, fit, fmtT, fmtHM, fmtDur, quote, esc, errWords, niceStep, showTip, hideTip, tipOn,
  LANES, LANE_NAMES, LANE_HEX, type Lane } from "./util";

const TRACK_H = 16, TRACK_GAP = 3;

export interface Geom { hs: number[]; tops: number[]; bottom: number; of: (ln: Lane) => { y: number; h: number } }

/** Lane heights: tall enough for every overlapping track, or one row each when `compact`. */
export function laneGeom(top: number, laneH: number, compact = false): Geom {
  const tracks = model().tracks;
  const hs = LANES.map(ln => (compact ? laneH : Math.max(laneH, tracks[ln] * (TRACK_H + TRACK_GAP) + 18)));
  const tops = hs.map((_, i) => top + hs.slice(0, i).reduce((a, b) => a + b, 0));
  return { hs, tops, bottom: top + hs.reduce((a, b) => a + b, 0), of: ln => ({ y: tops[LANES.indexOf(ln)], h: hs[LANES.indexOf(ln)] }) };
}

export function segTip(s: Seg, t: number): string {
  const fc = s.attrs["nandi.first_chunk_ms"];
  let head: string, kind: string;
  if (s.lane === "hear") { head = quote(s.attrs.transcript); kind = s.addressed ? "Said to Nandi" : "Heard, not for Nandi"; }
  else if (s.lane === "speak") { head = quote(s.attrs.text); kind = s.reply_to ? "Reply" : s.wake_ack ? "Answer to its name" : "Announcement"; }
  else if (s.lane === "act") { head = s.attrs["nandi.tool"] || "Tool"; kind = s.running ? "Tool running" : s.attrs["nandi.tool.ok"] === false || !s.ok ? "Tool failed" : "Tool ran"; }
  else if (s.name === "nandi.memory.recall") { head = "Memory recall"; kind = `${s.attrs["nandi.memory.hits"] ?? 0} facts found`; }
  else { head = s.attrs["nandi.model"] || "Model call"; kind = s.bg ? `${JOB[s.name] || "Background job"}, in the background` : "Model call for a turn"; }
  const toks = s.attrs["nandi.tokens.out"] != null ? `<br>${esc(s.attrs["nandi.tokens.in"] ?? "?")} tokens in, ${esc(s.attrs["nandi.tokens.out"])} out${s.attrs["nandi.tokens_per_sec"] ? `, ${Number(s.attrs["nandi.tokens_per_sec"]).toFixed(1)} per second` : ""}` : "";
  return `<b>${esc(head)}</b><span class="dim">${esc(kind)}</span><br>${fmtT(s.start)}, ${s.running ? "running for" : "took"} ${fmtDur(durAt(s, t))}`
    + `${fc != null ? `<br>First word after ${fmtDur(fc)}` : ""}${toks}${!s.ok && s.error ? `<br><span style="color:#ff8b8c">${esc(s.error)}</span>` : ""}`
    + `${model().turnOf(s) ? '<br><span class="dim">Click to open this turn</span>' : ""}`;
}

export interface LaneOpts {
  w: number; lo: number; hi: number; now: number; gut: number; top: number; laneH: number;
  labels?: boolean; counts?: boolean; focus?: string; skipAmbient?: boolean; relTo?: number;
  compact?: boolean;   // one row per lane (overlapping work drawn on top of each other)
  onSolo?: () => void;
}

export type Xr = ((ts: number) => number) & { geom?: Geom };

export function drawLanes(svg: SVGSVGElement, o: LaneOpts): Xr {
  const m = model();
  const { w, lo, hi, now, gut, top, laneH } = o;
  const span = Math.max(1e-6, hi - lo);
  const xr: Xr = ts => gut + ((Math.min(hi, Math.max(lo, ts)) - lo) / span) * (w - gut - 12);
  const G = laneGeom(top, laneH, o.compact), bottom = G.bottom;
  const step = niceStep(span, w - gut - 12);
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
    el("line", { x1: xr(t), x2: xr(t), y1: top - 6, y2: bottom, stroke: "rgba(150,170,230,0.08)" }, svg);
    const lab = o.relTo != null ? (t - o.relTo < 0 ? `−${Math.round(o.relTo - t)} s` : `+${Math.round(t - o.relTo)} s`) : step < 60 ? fmtT(t) : fmtHM(t);
    text(svg, xr(t), bottom + 20, lab, { class: "tick", "text-anchor": "middle" });
  }
  LANES.forEach((ln, i) => {
    const y = G.tops[i] + 5, hh = G.hs[i] - 10;
    el("rect", { x: gut - 6, y, width: w - gut - 6, height: hh, rx: hh / 2, fill: `color-mix(in srgb, ${LANE_HEX[ln]} 6%, transparent)`, stroke: `color-mix(in srgb, ${LANE_HEX[ln]} 15%, transparent)` }, svg);
    el("circle", { cx: 10, cy: y + hh / 2, r: 4.5, fill: LANE_HEX[ln] }, svg);
    const dim = o.counts && state.solo && state.solo !== ln;
    text(svg, 22, y + hh / 2 + 5, LANE_NAMES[ln], { class: "lane-name", opacity: dim ? 0.4 : 1, "text-decoration": o.counts && state.solo === ln ? "underline" : null });
    if (o.counts) {
      const hit = el("rect", { x: 0, y, width: gut - 14, height: hh, fill: "transparent", class: "lane-hit", tabindex: 0, role: "button", "aria-label": state.solo === ln ? "Show every lane" : `Show only ${LANE_NAMES[ln]}` }, svg);
      const solo = () => { state.solo = state.solo === ln ? null : ln; o.onSolo?.(); };
      hit.addEventListener("click", solo);
      hit.addEventListener("keydown", e => { const k = (e as KeyboardEvent).key; if (k === "Enter" || k === " ") { e.preventDefault(); solo(); } });
      tipOn(hit, () => (state.solo === ln ? "Click to show every lane" : `Click to show only ${LANE_NAMES[ln]}`));
      const n = m.segs.filter(s => s.lane === ln && s.start <= now && s.end >= lo && s.start <= hi).length;
      text(svg, 22 + LANE_NAMES[ln].length * 8.4 + 8, y + hh / 2 + 5, String(n), { class: "lane-count" });
    }
  });
  const g = el("g", {}, svg);
  for (const s of m.segs) {
    if (s.start > now || s.end < lo || s.start > hi) continue;
    if (o.skipAmbient && s.lane === "hear" && !s.addressed) continue;
    const end = Math.min(s.end, now), running = s.end > now;
    const n = o.compact ? 1 : m.tracks[s.lane], h = n > 1 ? TRACK_H : o.compact ? Math.min(22, laneH - 14) : 22, L = G.of(s.lane);
    const block = n * h + (n - 1) * TRACK_GAP;
    const y = L.y + (L.h - block) / 2 + (n > 1 ? s.track * (h + TRACK_GAP) : 0);
    const x0 = xr(s.start), x1 = Math.max(xr(end), x0 + 5), r = h / 2;
    const tt = m.turnOf(s);
    const grp = el("g", { class: "seg", tabindex: tt ? 0 : null, "data-trace": tt || s.trace }, g);
    if (o.focus && !s.bg && s.lane === "think" && s.trace !== o.focus) grp.setAttribute("opacity", "0.35");
    if (o.counts && state.solo && s.lane !== state.solo) grp.setAttribute("opacity", "0.14");
    const c = LANE_HEX[s.lane];
    const ambient = s.lane === "hear" && !s.addressed;
    const announce = s.lane === "speak" && !s.reply_to && !s.wake_ack;
    if (running && !ambient) grp.setAttribute("style", `filter: drop-shadow(0 0 8px ${c})`);
    let ink = "#0D1426";
    const fc = s.attrs["nandi.first_chunk_ms"];
    if (!s.ok && !running) {
      el("rect", { x: x0, y, width: x1 - x0, height: h, rx: r, fill: "rgba(220,60,61,0.22)", stroke: "#dc3c3d", "stroke-width": 1.5 }, grp);
      ink = "var(--moon)";
    } else if (s.bg) {
      el("rect", { x: x0, y, width: x1 - x0, height: h, rx: r, fill: "url(#hatch)", stroke: c, "stroke-opacity": 0.6 }, grp);
      ink = "var(--moon)";
    } else if (ambient || announce) {
      el("rect", { x: x0, y, width: x1 - x0, height: h, rx: r, fill: `color-mix(in srgb, ${c} ${ambient ? 14 : 22}%, transparent)`, stroke: announce ? c : null, "stroke-opacity": 0.55 }, grp);
      ink = ambient ? "#B5BCD6" : "var(--moon)";
    } else if (s.name === "nandi.model" && (fc != null || running)) {
      // Hollow until the first word, filled after: the wait is visible.
      el("rect", { x: x0 + 0.75, y: y + 0.75, width: Math.max(1, x1 - x0 - 1.5), height: h - 1.5, rx: r, fill: `color-mix(in srgb, ${c} 14%, transparent)`, stroke: c, "stroke-width": 1.5, class: running ? "waiting" : null }, grp);
      if (fc != null) {
        const fct = s.start + fc / 1000;
        if (fct <= end) el("rect", { x: Math.min(xr(fct), x1 - 5), y, width: Math.max(5, x1 - xr(fct)), height: h, rx: r, fill: "url(#g-think)" }, grp);
      }
      ink = "var(--moon)";
    } else {
      el("rect", { x: x0, y, width: x1 - x0, height: h, rx: r, fill: `url(#g-${s.lane})` }, grp);
      if (x1 - x0 > r * 2) el("rect", { x: x0 + r * 0.7, y: y + 1.2, width: Math.max(0, x1 - x0 - r * 1.4), height: 1.3, rx: 0.6, fill: "rgba(255,255,255,0.4)" }, grp);
    }
    if (o.labels && x1 - x0 > 48) {
      const label = s.lane === "hear" ? s.attrs.transcript : s.lane === "speak" ? s.attrs.text : s.lane === "act" ? s.attrs["nandi.tool"]
        : s.name === "nandi.memory.recall" ? "memory" : s.bg ? `${JOB[s.name] || "Background"}, ${s.attrs["nandi.model"] ?? ""}` : s.attrs["nandi.model"];
      text(grp, x0 + Math.max(8, r * 0.8), y + h / 2 + 4, fit(String(label || ""), x1 - x0 - r * 1.6), { fill: ink, "font-size": h < 20 ? 11 : 11.5, "font-family": "Segoe UI Variable Text, Segoe UI, sans-serif", "pointer-events": "none", "font-weight": 600 });
    }
    grp.addEventListener("mousemove", e => showTip(e as MouseEvent, segTip(s, now)));
    grp.addEventListener("mouseleave", hideTip);
    const open = () => { if (tt) location.hash = `#/trace/${tt}`; };
    grp.addEventListener("click", e => { e.stopPropagation(); open(); });
    grp.addEventListener("keydown", e => { if ((e as KeyboardEvent).key === "Enter") open(); });
  }
  // A turn that ended without a reply: a red diamond where it ended.
  for (const t of m.turns.filter(t => !t.ok && t.end <= now && t.end >= lo && t.end <= hi)) {
    const xx = xr(t.end), th = G.of("think"), cy = th.y + th.h / 2;
    const fg = el("g", { class: "seg", "data-trace": t.trace, tabindex: 0 }, g);
    el("circle", { cx: xx, cy, r: 14, fill: "rgba(220,60,61,0.20)" }, fg);
    el("rect", { x: xx - 6, y: cy - 6, width: 12, height: 12, rx: 2, fill: "var(--critical)", transform: `rotate(45 ${xx} ${cy})`, stroke: "#0F1628", "stroke-width": 1.5 }, fg);
    tipOn(fg, () => `<b>Turn ended without a reply</b>${esc(said(t))}<br>${esc(errWords(t.error))} after ${fmtDur(t.dur)}<br><span class="dim">Click for the case file</span>`);
    const go = () => { location.hash = `#/case/${t.trace}`; };
    fg.addEventListener("click", e => { e.stopPropagation(); go(); });
    fg.addEventListener("keydown", e => { if ((e as KeyboardEvent).key === "Enter") go(); });
  }
  xr.geom = G;
  return xr;
}
