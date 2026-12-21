// Capabilities, Services and Logs: the views that list things and open one of them.

import { store } from "../store";
import { model, checkName } from "../model";
import { $, esc, api, fmtT, fmtWhen, fmtDur, fmtAgo, pct, pill, bindRows, healthKey, statusHex, tipOn, type StatusKey } from "../util";

const crumbs = (...parts: [string, string?][]) =>
  `<div class="crumbs"><a href="#/">Nandi</a>${parts.map(([label, href]) => `<span>/</span>${href ? `<a href="${href}">${esc(label)}</a>` : `<span>${esc(label)}</span>`}`).join("")}</div>`;

const loading = (view: HTMLElement, crumb: string) => { view.innerHTML = `${crumb}<section class="panel"><p class="quiet">Loading…</p></section>`; };
const failedTo = (view: HTMLElement, what: string, err: unknown) => {
  const s = view.querySelector("section");
  if (s) s.innerHTML = `<p class="quiet">Couldn't load ${esc(what)}: ${esc((err as Error).message)}</p>`;
};

let capsSeq = 0;
let svcsSeq = 0;
let logsSeq = 0;

// ---------------------------------------------------------------- capabilities

interface Capability {
  name: string; description: string; functions: string[]; confirm: string; source: string; enabled: number;
  reason: string | null; status: string; runs: number; failures: number; success_rate: number | null;
  avg_ms: number | null; p95_ms: number | null; last_run: number | null; last_error: string | null; last_trace: string | null;
}
const CAP_STATUS: Record<string, StatusKey> = { Executing: "running", Failed: "failed", Disabled: "unknown", Idle: "idle", "Never used": "unknown" };

export async function renderCapabilities(view: HTMLElement, name?: string): Promise<void> {
  const seq = ++capsSeq;
  const crumb = name ? crumbs(["Capabilities", "#/capabilities"], [name]) : crumbs(["Capabilities"]);
  loading(view, crumb);
  let data: { store: string; capabilities: Capability[] };
  try { data = await api(`/api/capabilities?days=7`); } catch (err) { if (seq === capsSeq) failedTo(view, "capabilities", err); return; }
  if (seq !== capsSeq) return;
  const now = store.now();
  if (!name) {
    const caps = data.capabilities;
    view.innerHTML = `${crumb}<section class="panel enter">
      <div class="panel-head"><div><h2>Capabilities</h2><p>${caps.length ? `What Nandi can do, with the last 7 days of use. ${caps.filter(c => c.runs).length} of ${caps.length} were used.` : "No capability list yet: it is written when a Nandi runtime starts (python -m nandi serve or voice)."}</p></div></div>
      ${caps.length ? `<table class="feed"><thead><tr><th>Capability</th><th>Source</th><th>Status</th><th>Runs</th><th>Success</th><th>Typical</th><th>Slowest 5%</th><th>Last run</th></tr></thead><tbody>
      ${caps.map(c => `<tr class="go" data-href="#/capabilities/${encodeURIComponent(c.name)}" tabindex="0">
        <td><b style="font-weight:600">${esc(c.name)}</b><span class="id" style="font-family:var(--text);max-width:52ch;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(c.description)}</span></td>
        <td><span class="capchip">${esc(c.source)}</span>${c.confirm && c.confirm !== "none" ? ` <span class="capchip" title="Asks before acting">asks first</span>` : ""}</td>
        <td>${pill(CAP_STATUS[c.status] || "unknown", c.status)}</td>
        <td class="num">${c.runs}</td><td class="num">${pct(c.success_rate)}</td>
        <td class="num">${fmtDur(c.avg_ms)}</td><td class="num">${fmtDur(c.p95_ms)}</td>
        <td class="num" style="color:var(--haze)">${c.last_run ? fmtAgo(now - c.last_run) : "–"}</td></tr>`).join("")}</tbody></table>` : ""}
    </section>`;
    bindRows(view);
    return;
  }
  const c = data.capabilities.find(x => x.name === name);
  if (!c) {
    view.querySelector("section")!.innerHTML = `<p class="quiet">Nandi has no capability called ${esc(name)}.</p>`;
    return;
  }
  const runs = model().spans.filter(s => s.name === "nandi.tool" && s.attrs["nandi.tool"] === name).reverse();
  view.innerHTML = `${crumb}
  <section class="panel enter">
    <div class="trace-hero">
      <div>${pill(CAP_STATUS[c.status] || "unknown", c.status)}<h1 class="said">${esc(c.name)}</h1>
        <p style="margin:0;color:var(--haze);font-size:15px;max-width:80ch">${esc(c.description)}</p></div>
      <div class="stats">
        <div class="stat"><div class="v">${c.runs}</div><div class="k">Runs, 7 days</div></div>
        <div class="stat"><div class="v">${pct(c.success_rate)}</div><div class="k">Succeeded</div></div>
        <div class="stat"><div class="v">${fmtDur(c.avg_ms)}</div><div class="k">Typical time</div></div>
        <div class="stat"><div class="v">${fmtDur(c.p95_ms)}</div><div class="k">Slowest 5%</div></div>
      </div>
    </div>
  </section>
  <section class="two">
    <div class="panel enter" style="animation-delay:80ms">
      <div class="panel-head"><div><h2>Runs in this window</h2><p>${runs.length ? "Newest first. Open one to see its turn." : "None in the loaded window. Pick a longer window at the top."}</p></div></div>
      ${runs.length ? `<table class="feed"><thead><tr><th>Time</th><th>Status</th><th>Took</th><th>Error</th></tr></thead><tbody>${runs.map(s => {
        const ok = s.ok && s.attrs["nandi.tool.ok"] !== false;
        return `<tr class="go" data-href="#/trace/${esc(s.trace)}" tabindex="0"><td class="t">${fmtT(s.start)}</td><td>${s.running ? pill("running") : ok ? pill("done") : pill("failed")}</td><td class="num">${fmtDur(s.dur)}</td><td style="color:#ff8b8c">${esc(s.error || "")}</td></tr>`;
      }).join("")}</tbody></table>` : ""}
    </div>
    <div class="panel enter" style="animation-delay:120ms">
      <div class="panel-head"><div><h2>About it</h2></div></div>
      <dl class="kv">
        <dt>Source</dt><dd>${esc(c.source === "built-in" ? "Built into Nandi" : c.source.replace(/^mcp:/, "MCP server "))}</dd>
        <dt>Asks first</dt><dd>${c.confirm && c.confirm !== "none" ? `Yes (${esc(c.confirm)})` : "No"}</dd>
        <dt>Enabled</dt><dd>${c.enabled ? "Yes" : `No${c.reason ? `: ${esc(c.reason)}` : ""}`}</dd>
        <dt>Setup</dt><dd class="dim">Not reported: Nandi doesn't record yet whether a capability needs settings or keys before it works.</dd>
        <dt>Functions</dt><dd>${c.functions.map(f => `<span class="capchip" style="margin:0 6px 4px 0">${esc(f)}</span>`).join("") || "–"}</dd>
        <dt>Last run</dt><dd>${c.last_run ? `${fmtWhen(c.last_run, now)}${c.last_trace ? `, <a href="#/trace/${esc(c.last_trace)}" style="border-bottom:1px solid var(--edge-strong)">open its turn</a>` : ""}` : "Never in 7 days"}</dd>
        ${c.last_error ? `<dt>Last error</dt><dd style="color:#ff8b8c">${esc(c.last_error)}</dd>` : ""}
      </dl>
    </div>
  </section>`;
  bindRows(view);
}

// ---------------------------------------------------------------- services

interface Service { name: string; state: string; status: string; detail: string; ms: number | null; checked: number; stale: boolean; uptime: number | null; samples: number; last_ok: number | null; last_fail: number | null; last_fail_detail: string | null }
const SERVICE_KEY: Record<string, StatusKey> = { Online: "ok", Degraded: "warn", Offline: "fail", Unknown: "unknown" };

export async function renderServices(view: HTMLElement, name?: string): Promise<void> {
  const seq = ++svcsSeq;
  const crumb = name ? crumbs(["System", "#/system"], [checkName(name)]) : crumbs(["Services"]);
  loading(view, crumb);
  const now = store.now();
  if (!name) {
    let data: { services: Service[]; interval_secs: number };
    try { data = await api(`/api/services`); } catch (err) { if (seq === svcsSeq) failedTo(view, "services", err); return; }
    if (seq !== svcsSeq) return;
    const procs = store.processes;
    view.innerHTML = `${crumb}
    <section class="panel enter">
      <div class="panel-head"><div><h2>Services</h2><p>${data.services.length ? `Each health check, run every ${Math.round(data.interval_secs / 60)} minutes by Nandi's background owner. Uptime is over the last 24 hours.` : "No health check has run yet. They start with a Nandi runtime."}</p></div></div>
      ${data.services.length ? `<table class="feed"><thead><tr><th>Service</th><th>State</th><th>Last result</th><th>Uptime, 24 h</th><th>Checked</th><th>Last failure</th></tr></thead><tbody>
      ${data.services.map(s => `<tr class="go" data-href="#/system/${encodeURIComponent(s.name)}" tabindex="0">
        <td><b style="font-weight:600">${esc(checkName(s.name))}</b><span class="id">${esc(s.name)}</span></td>
        <td>${pill(SERVICE_KEY[s.state] || "unknown", s.state)}</td>
        <td style="max-width:48ch">${esc(s.detail)}</td>
        <td class="num">${pct(s.uptime)} <span style="color:var(--faint)">of ${s.samples}</span></td>
        <td class="num" style="color:var(--haze)">${fmtAgo(now - s.checked)}</td>
        <td class="num" style="color:var(--haze)">${s.last_fail ? fmtAgo(now - s.last_fail) : "–"}</td></tr>`).join("")}</tbody></table>` : ""}
    </section>
    <section class="panel enter" style="animation-delay:80ms">
      <div class="panel-head"><div><h2>Nandi's processes</h2><p>From their heartbeats. A process is not responding when its heartbeat is three intervals late.</p></div></div>
      ${procs.length ? `<table class="feed"><thead><tr><th>Process</th><th>State</th><th>Started</th><th>Heartbeat</th><th>Dropped telemetry</th></tr></thead><tbody>
      ${procs.map(p => `<tr><td><b style="font-weight:600">${esc(p.service)}</b><span class="id">pid ${p.pid}${p.owner ? ", runs the background jobs" : ""}</span></td>
        <td>${pill(p.state === "running" ? "ok" : p.state === "stopped" ? "unknown" : "fail", p.state === "running" ? "Running" : p.state === "stopped" ? "Stopped" : "Not responding")}</td>
        <td class="num" style="color:var(--haze)">${fmtWhen(p.started, now)}</td>
        <td class="num" style="color:var(--haze)">${p.stopped ? `stopped ${fmtAgo(now - p.stopped)}` : fmtAgo(now - p.heartbeat)}</td>
        <td class="num">${p.dropped ? `<span style="color:var(--warning)">${p.dropped}</span>` : "0"}</td></tr>`).join("")}</tbody></table>`
      : `<p class="quiet">No Nandi process has reported in the last day. Start one with <code>python -m nandi serve</code> or <code>python -m nandi voice</code>.</p>`}
    </section>`;
    bindRows(view);
    return;
  }
  let data: { history: { ts: number; status: string; detail: string; ms: number | null }[]; since: number };
  try { data = await api(`/api/services/${encodeURIComponent(name)}?hours=24`); } catch (err) { if (seq === svcsSeq) failedTo(view, checkName(name), err); return; }
  if (seq !== svcsSeq) return;
  const hist = data.history;
  const last = hist[hist.length - 1];
  const stale = !last || now - last.ts > 2 * store.intervalSecs;
  const key: StatusKey = stale ? "unknown" : healthKey(last.status);
  const ok = hist.filter(h => healthKey(h.status) === "ok").length;
  const bad = hist.filter(h => healthKey(h.status) !== "ok").reverse();
  view.innerHTML = `${crumb}
  <section class="panel enter">
    <div class="trace-hero">
      <div>${pill(key, stale ? "Unknown" : key === "ok" ? "Online" : key === "warn" ? "Degraded" : "Offline")}<h1 class="said">${esc(checkName(name))}</h1>
        <p style="margin:0;color:var(--haze);font-size:15px">${last ? `${esc(last.detail)}. Checked ${fmtAgo(now - last.ts)}.` : "No result in the last 24 hours."}</p></div>
      <div class="stats">
        <div class="stat"><div class="v">${hist.length ? pct(ok / hist.length) : "–"}</div><div class="k">Uptime, 24 h</div></div>
        <div class="stat"><div class="v">${hist.length}</div><div class="k">Checks</div></div>
        <div class="stat"><div class="v">${bad.length}</div><div class="k">Not passing</div></div>
      </div>
    </div>
    <svg id="svc-strip" role="img" aria-label="Each check over the last 24 hours" style="display:block;width:100%;height:70px"></svg>
    <p class="hint">Each mark is one check over the last 24 hours: green passing, amber warning, red failing. Gaps are times no check ran (Nandi wasn't running).</p>
  </section>
  <section class="panel enter" style="animation-delay:80ms">
    <div class="panel-head"><div><h2>When it wasn't passing</h2><p>${bad.length ? "Newest first" : "It passed every check in the last 24 hours."}</p></div></div>
    ${bad.length ? `<table class="feed"><thead><tr><th>Time</th><th>Result</th><th>Detail</th><th>Took</th></tr></thead><tbody>${bad.slice(0, 100).map(h => `<tr><td class="t">${fmtWhen(h.ts, now)}</td><td>${pill(healthKey(h.status))}</td><td>${esc(h.detail)}</td><td class="num">${fmtDur(h.ms)}</td></tr>`).join("")}</tbody></table>` : ""}
  </section>`;
  drawStrip(hist, data.since, now);
}

function drawStrip(hist: { ts: number; status: string; detail: string; ms: number | null }[], lo: number, hi: number): void {
  const svg = $<SVGSVGElement>("#svc-strip");
  if (!svg) return;
  const w = svg.clientWidth || 1000, H = 70, pad = 8;
  const span = Math.max(1e-6, hi - lo);
  const xs = (ts: number) => pad + ((ts - lo) / span) * (w - 2 * pad);
  svg.setAttribute("viewBox", `0 0 ${w} ${H}`);
  const ns = "http://www.w3.org/2000/svg";
  const add = (name: string, a: Record<string, string | number>) => { const n = document.createElementNS(ns, name); for (const [k, v] of Object.entries(a)) n.setAttribute(k, String(v)); svg.appendChild(n); return n; };
  add("rect", { x: pad, y: 18, width: w - 2 * pad, height: 26, rx: 13, fill: "rgba(255,255,255,0.035)" });
  for (const h of hist) {
    const k = healthKey(h.status), x = xs(h.ts);
    const mark = add("rect", { x: x - 2, y: k === "ok" ? 22 : 16, width: 4, height: k === "ok" ? 18 : 30, rx: 2, fill: statusHex(k), opacity: k === "ok" ? 0.75 : 1 });
    tipOn(mark, () => `<b>${fmtT(h.ts)}</b>${esc(h.detail)}${h.ms != null ? `<br><span class="dim">took ${fmtDur(h.ms)}</span>` : ""}`);
  }
  for (const [ts, anchor] of [[lo, "start"], [hi, "end"]] as const) {
    const t = add("text", { x: xs(ts), y: 62, "text-anchor": anchor, class: "tick" });
    t.textContent = fmtWhen(ts, hi);
  }
}

// ---------------------------------------------------------------- logs

interface LogRow { id: number; ts: number; level: string; logger: string; msg: string; trace: string | null; span: string | null; exc: string | null; service: string }

const LEVELS: [string, number][] = [["Everything", 0], ["Info and above", 20], ["Warnings and errors", 30], ["Errors only", 40]];
const SINCE: [string, number][] = [["15 minutes", 15], ["1 hour", 60], ["24 hours", 1440], ["7 days", 10080]];
export const logFilters = { since: 60, level: 20, logger: "", trace: "", q: "" };

export async function renderLogs(view: HTMLElement, trace?: string): Promise<void> {
  if (trace) logFilters.trace = trace;
  const f = logFilters;
  view.innerHTML = `${crumbs(["Logs"])}
  <section class="panel enter">
    <div class="panel-head"><div><h2>Logs</h2><p>Every process's log lines, newest first. Secrets are removed before they are stored.</p></div></div>
    <form class="filters" id="log-form" autocomplete="off">
      <label>Time<select name="since">${SINCE.map(([l, v]) => `<option value="${v}" ${v === f.since ? "selected" : ""}>Last ${l}</option>`).join("")}</select></label>
      <label>Level<select name="level">${LEVELS.map(([l, v]) => `<option value="${v}" ${v === f.level ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label>Component<input name="logger" value="${esc(f.logger)}" placeholder="nandi.voice"></label>
      <label>Execution id<input name="trace" value="${esc(f.trace)}" placeholder="trace id"></label>
      <label class="grow">Text<input name="q" value="${esc(f.q)}" placeholder="Words in the message"></label>
      <button type="button" class="linklike" id="log-clear">Clear filters</button>
    </form>
    <div id="log-box"><p class="quiet">Loading…</p></div>
  </section>`;
  const form = $<HTMLFormElement>("#log-form", view)!;
  let timer: number | undefined;
  const read = () => {
    const d = new FormData(form);
    f.since = +(d.get("since") || 60);
    f.level = +(d.get("level") || 0);
    f.logger = String(d.get("logger") || "").trim();
    f.trace = String(d.get("trace") || "").trim();
    f.q = String(d.get("q") || "").trim();
    clearTimeout(timer);
    timer = window.setTimeout(() => loadLogs(view), 250);
  };
  form.addEventListener("input", read);
  form.addEventListener("change", read);
  form.addEventListener("submit", e => e.preventDefault());
  $("#log-clear", view)!.addEventListener("click", () => {
    Object.assign(f, { since: 60, level: 20, logger: "", trace: "", q: "" });
    renderLogs(view);
  });
  await loadLogs(view);
}

export async function loadLogs(view: HTMLElement): Promise<void> {
  const seq = ++logsSeq;
  const f = logFilters, box = $("#log-box", view);
  if (!box) return;
  const p = new URLSearchParams({ since: String(store.now() - f.since * 60), level: String(f.level), limit: "500" });
  if (f.logger) p.set("logger", f.logger);
  if (f.trace && /^[0-9a-zA-Z]+$/.test(f.trace)) p.set("trace", f.trace);
  if (f.q) p.set("q", f.q);
  let data: { logs: LogRow[] };
  try { data = await api(`/api/logs?${p}`); } catch (err) { if (seq === logsSeq) box.innerHTML = `<p class="quiet">Couldn't load the logs: ${esc((err as Error).message)}</p>`; return; }
  if (seq !== logsSeq) return;
  const now = store.now();
  const html = data.logs.length ? `<p class="hint" style="margin-bottom:8px">${data.logs.length}${data.logs.length === 500 ? "+ (the newest 500)" : ""} lines</p>
    <div class="logs loglist">${data.logs.map(l => `<div class="logrow ${l.level === "WARNING" ? "w" : l.level === "ERROR" || l.level === "CRITICAL" ? "e" : ""}">
      <span class="lv">${fmtWhen(l.ts, now)}</span><span class="lvl">${esc(l.level.toLowerCase())}</span><span class="lg">${esc(l.logger)}</span>
      <span class="msg">${esc(l.msg)}${l.trace ? ` <a href="#/trace/${esc(l.trace)}" class="tr">${esc(l.trace.slice(0, 12))}</a>` : ""}${l.exc ? `<details><summary>Stack trace</summary><pre class="exc">${esc(l.exc)}</pre></details>` : ""}</span></div>`).join("")}</div>`
    : `<p class="quiet">No log lines match. ${f.level >= 30 ? "No warning or error in this time, which is good." : "Try a longer time or fewer filters."}</p>`;
  if (box.innerHTML !== html) box.innerHTML = html;
}
