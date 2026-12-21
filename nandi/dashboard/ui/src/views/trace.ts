// Traces: the list of turns, the Score of one turn (its real steps on the four lanes, each
// expandable to attributes and log lines) and the case file of a failed turn.

import { store, type Span, type Log, type NEvent } from "../store";
import { model, said, diagnosisFor, JOB, LATENCY_WARN_MS, durAt } from "../model";
import { state } from "../state";
import { drawLanes, laneGeom } from "../lanes";
import { $, el, text, esc, api, fmtT, fmtWhen, fmtDur, quote, tidy, pill, errWords, defs, bindRows } from "../util";

interface TracePayload { store: string; trace: string; spans: Span[]; logs: Log[]; events: NEvent[] }

const BACKENDS: Record<string, string> = { ollama: "Ollama", mock: "the offline fallback" };
const STEP_NAMES: Record<string, string> = {
  "nandi.model": "Model call", "nandi.memory.recall": "Recalled memory", "nandi.tool": "Tool",
  stt: "Speech recognised", tts: "Spoke", "nandi.agent": "Agent", "nandi.snapshot.create": "Saved a snapshot",
};

// ---------------------------------------------------------------- the list

export function renderTraceList(view: HTMLElement): void {
  const m = model(), t = state.t;
  const turns = [...m.turns].reverse();
  view.innerHTML = tidy(`
  <div class="crumbs"><a href="#/">Nandi</a><span>/</span><span>Traces</span></div>
  <section class="panel enter">
    <div class="panel-head"><div><h2>Turns in this window</h2><p>${turns.length ? `${turns.length} turns, newest first. Open one to see its steps.` : "No turn in this window. Pick a longer window at the top."}</p></div></div>
    ${turns.length ? `<table class="feed"><thead><tr><th>Time</th><th>What you asked</th><th>Route</th><th>Status</th><th>First word</th><th>Took</th></tr></thead><tbody>
    ${turns.map(tr => {
      const kids = m.kidsOf(tr.trace);
      const fw = Math.max(0, ...kids.filter(s => s.name === "nandi.model").map(s => s.attrs["nandi.first_chunk_ms"] || 0));
      const tools = kids.filter(s => s.name === "nandi.tool").map(s => s.attrs["nandi.tool"]);
      const done = tr.end <= t;
      return `<tr class="go" data-trace="${esc(tr.trace)}" data-href="#/trace/${esc(tr.trace)}" tabindex="0">
        <td class="t">${fmtT(tr.start)}</td><td>${esc(said(tr))}<span class="id">${esc(tr.trace.slice(0, 16))}</span></td>
        <td><span class="capchip">${esc(tools[0] || tr.attrs["nandi.intent"] || "chat")}</span></td>
        <td>${!done ? pill("running") : tr.ok ? pill("done", "Replied") : pill("failed", "No reply")}</td>
        <td class="num" style="color:${fw > LATENCY_WARN_MS ? "#ffb08a" : "inherit"}">${fw ? fmtDur(fw) : "–"}</td>
        <td class="num">${fmtDur(durAt(tr, t))}</td></tr>`;
    }).join("")}</tbody></table>` : ""}
  </section>`);
  bindRows(view);
}

// ---------------------------------------------------------------- the Score

export async function renderTrace(view: HTMLElement, id: string): Promise<void> {
  view.innerHTML = `<div class="crumbs"><a href="#/">Nandi</a><span>/</span><a href="#/activity">Activity</a><span>/</span><span>Turn ${esc(id.slice(0, 16))}</span></div><section class="panel"><p class="quiet">Loading this turn…</p></section>`;
  let full: TracePayload;
  try {
    full = await api<TracePayload>(`/api/trace/${encodeURIComponent(id)}`);
  } catch (err) {
    view.querySelector("section")!.innerHTML = `<p class="quiet">Couldn't load this turn: ${esc((err as Error).message)}</p>`;
    return;
  }
  if (location.hash !== `#/trace/${id}`) return;     // the person moved on meanwhile
  const m = model();
  const spans = full.spans.map(s => ({ ...s, end: s.start + (s.dur ?? 0) / 1000 }));
  const tr = m.turns.find(t => t.trace === id) || spans.find(s => s.name === "nandi.turn") || spans[0];
  if (!tr) {
    view.querySelector("section")!.innerHTML = `<p class="quiet">No spans were recorded for ${esc(id)}. It may be older than the retention period.</p>`;
    return;
  }
  const inWindow = m.turns.some(t => t.trace === id);
  const req = inWindow ? m.requestOf(tr) : undefined, reply = m.replyOf(tr);
  const words = req?.attrs.transcript ?? tr.attrs["nandi.request"];
  const heading = words && String(words).trim() ? quote(words) : "A request whose words weren't kept";
  const kids = spans.filter(s => s.name !== "nandi.turn").sort((a, b) => a.start - b.start);
  const models = kids.filter(s => s.name === "nandi.model");
  const firstWord = Math.max(0, ...models.map(c => c.attrs["nandi.first_chunk_ms"] || 0));
  const overlaps = m.modelCalls.filter(s => s.trace !== id && s.start < tr.end && s.end > tr.start);
  const running = !isFinite(tr.end) || m.turns.find(t => t.trace === id)?.running;
  const isTurn = tr.name === "nandi.turn";
  view.innerHTML = tidy(`
  <div class="crumbs"><a href="#/">Nandi</a><span>/</span><a href="#/activity">Activity</a><span>/</span><span>${isTurn ? "Turn" : esc(tr.name)} ${esc(id.slice(0, 16))}</span></div>
  <section class="panel enter">
    <div class="trace-hero">
      <div>
        ${running ? pill("running") : tr.ok ? pill("done", reply ? "Replied" : "Done") : pill("failed", isTurn ? "No reply" : "Failed")}
        <h1 class="said">${isTurn ? esc(heading) : esc(tr.name)}</h1>
        <p style="margin:0;color:var(--haze);font-size:15px">${fmtWhen(tr.start, store.now())}. ${running ? "Still running." : tr.ok ? (reply ? `Nandi said ${esc(quote(reply.attrs.text))}, ${fmtDur((reply.start - tr.start) * 1000)} after the turn began.` : isTurn ? "No spoken reply was recorded (a typed or API request, or speech is off)." : "") : `It was ${esc(errWords(tr.error))} after ${fmtDur(tr.dur)}. <a href="#/case/${esc(id)}" style="color:var(--moon);border-bottom:1px solid var(--edge-strong)">Open the case file</a>`}</p>
      </div>
      <div class="stats">
        <div class="stat"><div class="v">${fmtDur(durAt(tr, store.now()))}</div><div class="k">Took</div></div>
        <div class="stat"><div class="v" style="color:${firstWord > LATENCY_WARN_MS ? "#ffb08a" : "var(--moon)"}">${firstWord ? fmtDur(firstWord) : "–"}</div><div class="k">Slowest first word</div></div>
        <div class="stat"><div class="v">${models.length}</div><div class="k">Model calls</div></div>
        <div class="stat"><div class="v">${kids.filter(s => s.name === "nandi.tool").length}</div><div class="k">Tools run</div></div>
      </div>
    </div>
    ${inWindow ? `<svg id="score" role="img" aria-label="This turn on the four lanes"></svg>` : `<p class="hint">This turn is older than the loaded window, so it isn't drawn on the lanes. Pick a longer window at the top to see it there.</p>`}
  </section>
  <section class="two">
    <div class="panel enter" style="animation-delay:80ms">
      <div class="panel-head"><div><h2>Steps</h2><p>Open a step to see its attributes, errors and log lines</p></div></div>
      ${kids.length ? `<table class="steps"><thead><tr><th>At</th><th>Step</th><th>Status</th><th>Took</th></tr></thead><tbody>
      ${kids.map((s, i) => {
        const fc = s.attrs["nandi.first_chunk_ms"];
        const name = s.name === "nandi.tool" ? `Ran ${esc(s.attrs["nandi.tool"])}` : esc(STEP_NAMES[s.name] || s.name);
        const note = s.name === "nandi.model" ? `${esc(s.attrs["nandi.model"])}${fc != null ? `, first word after ${fmtDur(fc)}` : ""}${s.attrs["nandi.tokens.out"] != null ? `, ${esc(s.attrs["nandi.tokens.out"])} tokens out` : ""}`
          : s.name === "nandi.memory.recall" ? `${esc(s.attrs["nandi.memory.hits"] ?? 0)} facts found` : s.error ? esc(s.error) : "";
        const lg = full.logs.filter(l => l.span === s.id || (!l.span && l.ts >= s.start - 0.05 && l.ts <= s.end + 0.05));
        return `<tr class="step" data-i="${i}" tabindex="0" aria-expanded="false"><td class="num" style="color:var(--haze)">+${(s.start - tr.start).toFixed(2)} s</td><td>${name}<div style="color:var(--haze);font-size:13px">${note}</div></td><td>${s.ok ? pill("done", "Done") : pill("failed", "Failed")}</td><td class="num">${fmtDur(s.dur)}</td></tr>
          <tr class="more" data-more="${i}" hidden><td colspan="4"><dl class="kv">${s.error ? `<dt>error</dt><dd style="color:#ff8b8c">${esc(s.error)}</dd>` : ""}${Object.entries(s.attrs).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("")}</dl>
          <div class="logs">${lg.map(logLine).join("") || '<span style="color:var(--haze)">No log lines during this step.</span>'}</div></td></tr>`;
      }).join("")}</tbody></table>` : `<p class="quiet">This trace has no steps below it.</p>`}
    </div>
    <div class="panel enter" style="animation-delay:120ms">
      <div class="panel-head"><div><h2>Also on Ollama during this turn</h2><p>Other model calls that overlapped it</p></div></div>
      ${overlaps.length ? overlaps.map(o => `<div class="callout ${m.turnTraces.has(o.trace) ? "" : "contention"}" style="margin-bottom:10px">
        <p style="margin:0">${m.turnTraces.has(o.trace) ? `Another turn: <a href="#/trace/${esc(o.trace)}" style="border-bottom:1px solid var(--edge-strong)">${esc(said(m.turns.find(t => t.trace === o.trace)!))}</a>` : esc(JOB[o.name] || "Background model call")}</p>
        <p style="margin:2px 0 0;color:var(--haze);font-size:13.5px">${esc(o.attrs["nandi.model"])}, ${fmtT(o.start)} to ${isFinite(o.end) ? fmtT(o.end) : "now"} (${fmtDur(durAt(o, store.now()))})</p></div>`).join("") : `<p class="quiet">${inWindow ? "Nothing else used Ollama during this turn." : "Not known: this turn is outside the loaded window."}</p>`}
      <h2 style="margin:18px 0 8px">Log lines</h2>
      <div class="logs">${full.logs.map(logLine).join("") || '<span style="color:var(--haze)">None.</span>'}</div>
      ${full.events.filter(e => e.kind !== "span.start").length ? `<h2 style="margin:18px 0 8px">Events</h2><div class="logs">${full.events.filter(e => e.kind !== "span.start").map(e => `<div><span class="lv">${fmtT(e.ts)}</span>${esc(e.kind)} ${esc(e.name)} ${esc(e.summary || "")}</div>`).join("")}</div>` : ""}
    </div>
  </section>`);
  for (const r of view.querySelectorAll<HTMLElement>("tr.step")) {
    const toggle = () => {
      const more = $<HTMLElement>(`tr[data-more="${r.dataset.i}"]`, view)!;
      more.hidden = !more.hidden;
      r.classList.toggle("open", !more.hidden);
      r.setAttribute("aria-expanded", String(!more.hidden));
    };
    r.addEventListener("click", toggle);
    r.addEventListener("keydown", e => { if (e.key === "Enter") toggle(); });
  }
  if (inWindow) drawScore(id, req, reply);
}

function drawScore(id: string, req?: Span & { end: number }, reply?: Span & { end: number }): void {
  const m = model(), tr = m.turns.find(t => t.trace === id)!;
  const svg = $<SVGSVGElement>("#score")!, w = svg.clientWidth || 1200, top = 66, laneH = 56, gut = 112;
  const now = store.now();
  const end = isFinite(tr.end) ? tr.end : now;
  const lo = Math.min(tr.start, req ? req.start : tr.start) - 4, hi = Math.max(end, reply && isFinite(reply.end) ? reply.end : end) + 4;
  const G = laneGeom(top, laneH), H = G.bottom + 64;
  svg.style.height = H + "px";
  svg.setAttribute("viewBox", `0 0 ${w} ${H}`);
  defs(svg);
  const xr = drawLanes(svg, { w, lo, hi, now, gut, top, laneH, labels: true, focus: id, skipAmbient: true, relTo: tr.start });
  for (const c of m.kidsOf(id).filter(s => s.name === "nandi.model" && s.attrs["nandi.first_chunk_ms"] != null)) {
    const fx = xr(c.start + c.attrs["nandi.first_chunk_ms"] / 1000), th = G.of("think");
    el("line", { x1: fx, x2: fx, y1: th.y + 4, y2: th.y + th.h - 4, stroke: "var(--moon)", "stroke-width": 2 }, svg);
  }
  for (const u of m.spans.filter(u => u.name === "stt" && u.addressed && u.end > lo && u.start < hi)) {
    const x0 = Math.max(gut, xr(u.start));
    text(svg, x0, top - 32, quote(u.attrs.transcript), { fill: u === req ? "var(--moon)" : "var(--haze)", "font-size": u === req ? 16 : 13.5, "font-family": "Bahnschrift, sans-serif" });
    el("line", { x1: x0, x2: x0, y1: top - 26, y2: top + 6, stroke: "#e24d8b", "stroke-opacity": 0.6 }, svg);
  }
  const yb = G.bottom + 48;
  if (reply) text(svg, Math.min(xr(reply.start), w - 440), yb, quote(reply.attrs.text), { fill: "var(--moon)", "font-size": 16, "font-family": "Bahnschrift, sans-serif" });
  else if (!tr.ok) text(svg, Math.min(xr(end) + 18, w - 90), G.of("think").y + G.of("think").h / 2 + 5, "No reply", { fill: "#ff8b8c", "font-size": 14, "font-family": "Bahnschrift, sans-serif" });
}

const logLine = (l: Log): string =>
  `<div><span class="lv">${fmtT(l.ts)}</span><span class="${l.level === "WARNING" ? "warn" : l.level === "ERROR" || l.level === "CRITICAL" ? "err" : ""}" style="display:inline-block;min-width:76px">${esc(l.level.toLowerCase())}</span>${esc(l.msg)}${l.exc ? `<pre class="exc">${esc(l.exc)}</pre>` : ""}</div>`;

// ---------------------------------------------------------------- the case file

export async function renderCase(view: HTMLElement, id: string): Promise<void> {
  const m = model();
  const tr = m.turns.find(t => t.trace === id);
  if (!tr) {           // not in the window: the Score view loads it from the API and links back here
    location.replace(`#/trace/${id}`);
    return;
  }
  const full = await api<TracePayload>(`/api/trace/${encodeURIComponent(id)}`).catch(() => null);
  if (location.hash !== `#/case/${id}`) return;
  const req = m.requestOf(tr), asked = said(tr);
  const mc = m.kidsOf(id).find(s => s.name === "nandi.model");
  const next = m.turns.find(t => t.start > tr.start), nextReply = next && m.replyOf(next);
  const again = m.spans.find(s => s.name === "stt" && s.addressed && s.start > tr.start && s.start < tr.end);
  const bgOver = m.modelCalls.filter(s => !m.turnTraces.has(s.trace) && s.start < tr.end && s.end > tr.start);
  const fcMs = mc?.attrs["nandi.first_chunk_ms"];
  const fcAt = mc && fcMs != null ? mc.start + fcMs / 1000 : null;
  const lastBgEnd = fcAt == null ? 0 : Math.max(0, ...bgOver.filter(o => o.end <= fcAt + 1).map(o => o.end));
  const logs = full?.logs ?? store.logs.filter(l => l.trace === id);
  const dg = diagnosisFor(id);
  const ev = ([
    req && [req.start, `You said ${esc(quote(req.attrs.transcript))}.`, "#e24d8b"],
    [tr.start, `Nandi started a turn (route: ${esc(tr.attrs["nandi.intent"] || "chat")})${mc ? ` and asked ${esc(mc.attrs["nandi.model"])}` : ""}.`, "#338ced"],
    ...bgOver.map(o => [o.start, `The ${esc((JOB[o.name] || "background job").toLowerCase())} asked ${esc(o.attrs["nandi.model"])} on the same Ollama, until ${isFinite(o.end) ? fmtT(o.end) : "now"}.`, "#fbb315"]),
    again && [again.start, `You spoke again: ${esc(quote(again.attrs.transcript))}. A second turn started.`, "#e24d8b"],
    fcAt != null && [fcAt, `The model's first word arrived, ${fmtDur(fcMs)} after it was asked.`, "#338ced"],
    ...m.kidsOf(id).filter(s => !s.ok).map(s => [s.end, `${esc(STEP_NAMES[s.name] || s.name)} failed: ${esc(s.error)}.`, "#dc3c3d"]),
    ...logs.filter(l => l.ts > tr.start + 1).map(l => [l.ts, `Log: ${esc(l.msg)}.`, "#9AA3C2"]),
    [tr.end, `The turn ended without a reply (${esc(errWords(tr.error))}).`, "#dc3c3d"],
  ].filter(Boolean) as [number, string, string][]).sort((a, b) => a[0] - b[0]);
  const steps = dg ? (Array.isArray(dg.fix_steps) ? dg.fix_steps : [String(dg.fix_steps)]) : [];
  const around = store.logs.filter(l => (l.level !== "INFO" && l.ts >= tr.start - 120 && l.ts <= tr.end + 60) || l.trace === id);
  view.innerHTML = tidy(`
  <div class="crumbs"><a href="#/">Nandi</a><span>/</span><a href="#/trace/${esc(id)}">Turn ${esc(id.slice(0, 16))}</a><span>/</span><span>Case file</span></div>
  <section class="panel enter">
    ${pill("failed", "Failed")}
    <h1 class="said" style="margin-bottom:4px">A turn ended without a reply</h1>
    <p style="margin:0;color:var(--haze)">${fmtWhen(tr.start, store.now())} to ${fmtT(tr.end)}. You asked ${esc(asked)}.</p>
  </section>
  <section class="case-grid">
    <div class="panel enter" style="animation-delay:80ms">
      <div class="panel-head"><div><h2>What happened</h2><p>From the spans and the log, in order</p></div></div>
      <ul class="stepper">${ev.map(([ts, txt, c]) => `<li style="--c:${c}"><span class="t">${fmtT(ts)}</span><span>${txt}</span></li>`).join("")}</ul>
    </div>
    <div class="enter" style="animation-delay:120ms">
      <div class="callout alert"><h3>Impact</h3><p>No reply to ${esc(asked)}.</p>${next ? `<p style="margin:0">Your next request was answered ${nextReply ? fmtDur((nextReply.start - next.start) * 1000) : "without a spoken reply"} after it started.</p>` : ""}</div>
      ${bgOver.length ? `<div class="callout contention"><h3>Also on Ollama at the time</h3>${bgOver.map(o => `<p style="margin:0 0 4px">${esc(JOB[o.name] || "Background job")}, ${esc(o.attrs["nandi.model"])}, ${fmtT(o.start)} to ${isFinite(o.end) ? fmtT(o.end) : "now"}</p>`).join("")}${lastBgEnd && fcAt != null ? `<p style="margin:8px 0 0;color:var(--haze);font-size:13.5px">The first word came ${fmtDur(Math.abs(fcAt - lastBgEnd) * 1000)} after a background call ended.</p>` : ""}</div>` : ""}
      <div class="callout"><h3>Where</h3><p style="margin:0">The orchestrator's turn in ${esc(tr.service)}${mc ? `, on ${esc(mc.attrs["nandi.model"])} through ${esc(BACKENDS[mc.attrs["nandi.backend"]] || mc.attrs["nandi.backend"] || "the model backend")}` : ""}.</p></div>
      <div class="callout"><h3>Nandi's diagnosis</h3>
        ${dg ? `<p><span class="badge">${esc(dg.model || "rules")}</span><span class="badge">${esc(dg.source)}</span><span class="badge">confidence ${esc(dg.confidence)}</span><span class="badge">${esc(dg.status)}</span></p>
        <p class="verbatim">${esc(dg.summary)}</p>
        <p class="verbatim" style="color:var(--haze);font-size:13.5px">${esc(dg.cause)}</p>
        ${steps.length ? `<h3 style="margin-top:12px">Suggested fix, as written</h3><ol class="fix">${steps.map(s => `<li>${esc(s)}</li>`).join("")}</ol>` : ""}`
        : `<p style="margin:0">No diagnosis mentions this turn. Run <code>python -m nandi diagnose</code> to have Nandi write one.</p>`}
      </div>
    </div>
  </section>
  <section class="panel enter" style="animation-delay:160ms">
    <div class="panel-head"><div><h2>Evidence</h2><p>Warnings and errors around this turn, and its own log lines</p></div></div>
    <div class="logs">${around.map(l => `<div><span class="lv">${fmtT(l.ts)}</span><span class="${l.level === "WARNING" ? "warn" : l.level === "ERROR" ? "err" : ""}" style="display:inline-block;min-width:76px">${esc(l.level.toLowerCase())}</span><span style="color:var(--haze)">${esc(l.logger)}</span> ${esc(l.msg)}</div>`).join("") || '<span style="color:var(--haze)">No warnings or errors near this turn.</span>'}</div>
  </section>`);
}
