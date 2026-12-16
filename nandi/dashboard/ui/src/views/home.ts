// Home: Nandi at the centre (the presence column), with what it relies on to the left, what
// it's doing and just did to the right, what it can do below it, and the four lanes of the
// last minutes as the floor under the projector.

import { store } from "../store";
import { model } from "../model";
import { componentsAt, healthMark, type Component } from "../live";
import { getProbe } from "../presence";
import { operationsAt, turnSteps, stepsHtml, OP_MARK, OP_WORD } from "../ops";
import { drawLanes } from "../lanes";
import { $, esc, api, fmtT, fmtDur, fmtAgo, defs, el } from "../util";

interface Cap { name: string; description: string; status: string; runs: number; failures: number; enabled: number; source: string; last_error: string | null }
let caps: Cap[] | null = null;
let capsErr = "";
let capsAt = 0;

export function renderHomeShell(view: HTMLElement): void {
  view.innerHTML = `
  <section class="rail rail-sys" aria-labelledby="sys-h">
    <h2 id="sys-h">What Nandi relies on</h2>
    <div id="sys-list"></div>
    <a class="more" href="#/system">System details</a>
  </section>
  <section class="caps-strip" aria-labelledby="caps-h">
    <h2 id="caps-h">What Nandi can do</h2>
    <div id="caps-list"><p class="quiet">Loading its capabilities…</p></div>
  </section>
  <section class="rail rail-now" aria-labelledby="now-h">
    <h2 id="now-h">Right now</h2>
    <div id="now-op"></div>
    <h2 class="sub">Earlier</h2>
    <ol id="earlier" class="earlier"></ol>
    <a class="more" href="#/activity">All activity</a>
  </section>
  <section class="floor" aria-labelledby="floor-h">
    <div class="floor-head"><h2 id="floor-h">The last 15 minutes</h2><a class="more" href="#/activity">Look back further on Activity</a></div>
    <svg id="floor" role="img" aria-label="What Nandi heard, thought, did and said in the last 15 minutes"></svg>
  </section>`;
  loadCaps(true);
}

function loadCaps(force = false): void {
  if (!force && Date.now() - capsAt < 30000) return;
  capsAt = Date.now();
  api<{ capabilities: Cap[] }>("/api/capabilities?days=7")
    .then(d => { caps = d.capabilities; capsErr = ""; renderCaps(); })
    .catch(err => { capsErr = (err as Error).message; renderCaps(); });
}

export function tickHome(): void {
  const now = store.now();
  renderSystem(now);
  renderNow(now);
  renderCaps();
  drawFloor(now);
  loadCaps();
}

// ---------------------------------------------------------------- left: what it relies on

function renderSystem(now: number): void {
  const box = $("#sys-list");
  if (!box) return;
  const comps = componentsAt(now, getProbe());
  const groups = [...new Set(comps.map(c => c.group))];
  const row = (c: Component) => {
    const bad = c.health !== "healthy";
    return `<li class="comp" data-h="${c.health}">
      <a class="comp-row" href="${c.href || "#/system"}"><span class="nm">${esc(c.name)}</span>${healthMark(c.health, c.word)}</a>
      ${bad ? `<p class="comp-why">${esc(c.sentence)}</p>` : ""}</li>`;
  };
  const html = groups.map(g => `<div class="grp"><h3>${esc(g)}</h3><ul>${comps.filter(c => c.group === g).map(row).join("")}</ul></div>`).join("");
  if (box.innerHTML !== html) box.innerHTML = html;
}

// ---------------------------------------------------------------- right: now and earlier

function renderNow(now: number): void {
  const box = $("#now-op"), list = $("#earlier");
  if (!box || !list) return;
  const m = model();
  const ops = operationsAt(now);
  // The request to show: one running now, else the latest within the last 10 minutes.
  const live = [...m.turns].reverse().find(t => t.start <= now && t.end > now);
  const recent = live || [...m.turns].reverse().find(t => now - t.start < 600);
  let html: string;
  if (recent) {
    const running = recent.end > now;
    html = `<p class="op-head">${running ? "Working on" : `Last request, ${fmtAgo(now - recent.start)}`}</p>
      ${stepsHtml(turnSteps(recent.trace, now))}
      <a class="more" href="#/trace/${esc(recent.trace)}">Open this request</a>`;
  } else {
    const bg = ops.find(o => o.status === "running");
    html = bg ? `<p class="op-head">In the background</p><p class="op-one">${OP_MARK.running}${bg.title}</p>`
      : `<p class="quiet">Nothing is running. ${m.turns.length ? `The last request was ${fmtAgo(now - m.turns[m.turns.length - 1].start)}.` : "No request in the loaded window."}</p>`;
  }
  if (box.innerHTML !== html) box.innerHTML = html;
  const earlier = ops.filter(o => o.key !== recent?.id).slice(0, 7);
  const lis = earlier.length ? earlier.map(o => `<li data-st="${o.status}">
      ${o.href ? `<a href="${o.href}">` : "<span>"}${OP_MARK[o.status]}<span class="t">${fmtT(o.ts)}</span><span class="what">${o.title}</span>${o.href ? "</a>" : "</span>"}
      <span class="sr">${OP_WORD[o.status]}${o.dur != null ? `, ${fmtDur(o.dur)}` : ""}</span></li>`).join("")
    : `<li class="quiet">Nothing else in the loaded window.</li>`;
  if (list.innerHTML !== lis) list.innerHTML = lis;
}

// ---------------------------------------------------------------- centre: what it can do

function renderCaps(): void {
  const box = $("#caps-list");
  if (!box) return;
  const m = model(), now = store.now();
  if (!caps) { if (capsErr) box.innerHTML = `<p class="quiet">Couldn't load capabilities: ${esc(capsErr)}</p>`; return; }
  if (!caps.length) { box.innerHTML = `<p class="quiet">No capability list yet. Nandi writes it when it starts (<code>python -m nandi start</code>).</p>`; return; }
  const runningNow = new Set(m.spans.filter(s => s.name === "nandi.tool" && s.start <= now && s.end > now).map(s => s.attrs["nandi.tool"]));
  const order = (c: Cap) => (runningNow.has(c.name) ? 0 : c.status === "Failed" ? 1 : c.runs ? 2 : 3);
  const sorted = [...caps].sort((a, b) => order(a) - order(b) || b.runs - a.runs || a.name.localeCompare(b.name));
  const html = `<ul class="caps">${sorted.map(c => {
    const st = runningNow.has(c.name) ? "running" : !c.enabled ? "off" : c.status === "Failed" ? "failed" : c.runs ? "used" : "unused";
    const word = { running: "running now", off: "turned off", failed: "last run failed", used: `${c.runs} run${c.runs === 1 ? "" : "s"} this week`, unused: "not used this week" }[st];
    return `<li><a class="cap" data-st="${st}" href="#/capabilities/${encodeURIComponent(c.name)}" title="${esc(c.description)}">
      <span class="cn">${esc(c.name)}</span><span class="cw">${esc(word)}</span></a></li>`;
  }).join("")}</ul>
  <p class="caps-foot"><a class="more" href="#/capabilities">All ${caps.length} capabilities, with what each does</a></p>`;
  if (box.innerHTML !== html) box.innerHTML = html;
}

// ---------------------------------------------------------------- the floor: the last 15 minutes

function drawFloor(now: number): void {
  const svg = $<SVGSVGElement>("#floor");
  if (!svg) return;
  const w = svg.clientWidth || 1200, lo = Math.max(store.lo, now - 15 * 60);
  svg.innerHTML = "";
  defs(svg);
  const xr = drawLanes(svg, { w, lo, hi: now, now, gut: 92, top: 10, laneH: 34, labels: true, compact: true });
  const H = xr.geom!.bottom + 26;
  svg.setAttribute("viewBox", `0 0 ${w} ${H}`);
  svg.style.height = `${H}px`;
  el("line", { x1: xr(now), x2: xr(now), y1: 4, y2: xr.geom!.bottom, stroke: "rgba(233,236,248,0.5)", "stroke-width": 1.5 }, svg);
}
