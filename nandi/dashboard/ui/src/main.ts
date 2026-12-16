// Nandi's page shell: loads the live store, keeps the presence column current, routes between
// pages and owns the shortcuts and the Find box.

import "./styles.css";
import { store } from "./store";
import { model, requestText, said, checkName } from "./model";
import { state, bounds, syncClock } from "./state";
import { mountPresence, renderPresence, toggleMute } from "./presence";
import { issuesAt } from "./live";
import { renderHomeShell, tickHome } from "./views/home";
import { renderActivityShell, tickActivity, syncZoom, setHL, applyHL, drawLine } from "./views/activity";
import { renderSystem, tickSystem, renderIssues, tickIssues } from "./views/system";
import { renderTrace, renderCase } from "./views/trace";
import { renderCapabilities, renderServices, renderLogs, loadLogs } from "./views/lists";
import { $, esc, fmtT, hideTip, SignedOut } from "./util";

const view = $<HTMLElement>("#view")!;
const shell = $<HTMLElement>("#shell")!;

// ---------------------------------------------------------------- the header

const LINK_WORDS: Record<string, string> = {
  connecting: "Connecting", live: "Live", reconnecting: "Reconnecting", polling: "Not live, every 15 s", "signed-out": "Signed out",
};
function renderBar(): void {
  const link = $("#link")!;
  link.dataset.link = store.link;
  link.textContent = LINK_WORDS[store.link];
  link.title = store.link === "live" ? "Connected: changes show within a second" : store.link === "signed-out"
    ? "Run python -m nandi dashboard to sign this browser in" : "The live connection to the dashboard server is down; the page retries";
  const btn = $<HTMLAnchorElement>("#issues-btn")!;
  if (!store.loaded) return;
  const list = issuesAt(store.now());
  const crit = list.filter(i => i.severity === "critical").length;
  const stopped = !store.processes.some(p => p.state === "running");
  btn.dataset.n = String(list.length);
  btn.dataset.sev = crit ? "critical" : list.length ? "warning" : stopped ? "off" : "none";
  btn.textContent = list.length ? `${list.length} issue${list.length === 1 ? "" : "s"}` : stopped ? "Nandi is stopped" : "No issues";
  btn.title = list.length ? list.map(i => i.what).join("\n") : stopped
    ? "No Nandi process is running, and none stopped unexpectedly" : "Every recent check passes and every running process answers";
}

// ---------------------------------------------------------------- rendering and routing

let renderQueued = false;
/** Redraw what depends on the clock and the data. Coalesced: many changes, one redraw. */
function render(): void {
  if (renderQueued) return;
  renderQueued = true;
  setTimeout(() => {
    renderQueued = false;
    if (!store.loaded) { renderBar(); return; }
    syncClock();
    renderBar();
    renderPresence();
    if (state.view === "home") tickHome();
    else if (state.view === "activity") tickActivity();
    else if (state.view === "system") tickSystem();
    else if (state.view === "issues") tickIssues();
    else if (state.view === "logs") refreshLogs();
  }, 0);
}

let logsAt = 0, logsSeen = 0;
function refreshLogs(): void {
  if (store.logs.length === logsSeen || Date.now() - logsAt < 5000) return;
  logsSeen = store.logs.length;
  logsAt = Date.now();
  loadLogs(view);
}

function setWindow(minutes: number): void {
  state.range = null;
  if (minutes > 60 && state.zoom && state.zoom < 600) state.zoom = 0;     // a long window reads best whole
  syncZoom();
  localStorage.setItem("nandi.dashboard.window", String(minutes));
  store.load(minutes).catch(showProblem);
}

function route(): void {
  const [, name, ...rest] = location.hash.split("/");
  const id = rest.length ? decodeURIComponent(rest.join("/")) : undefined;
  const views: Record<string, string> = { "": "home", activity: "activity", trace: id ? "trace" : "activity", case: "case",
    capabilities: "capabilities", system: id ? "service" : "system", services: id ? "service" : "system", logs: "logs", issues: "issues" };
  state.view = views[name || ""] || "home";
  // The home page puts Nandi in the middle; every other page docks it on the left.
  shell.dataset.layout = state.view === "home" ? "centre" : "docked";
  const nav = { trace: "activity", case: "activity", service: "system", issues: "" }[state.view] ?? state.view;
  for (const a of document.querySelectorAll<HTMLAnchorElement>(".nav a"))
    a.dataset.view === nav ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  hideTip();
  state.hl = null;
  if (state.view !== "activity") { state.live = true; state.range = null; }
  if (!store.loaded) return;
  if (state.view === "home") renderHomeShell(view);
  else if (state.view === "activity") renderActivityShell(view, render, setWindow);
  else if (state.view === "trace") renderTrace(view, id!);
  else if (state.view === "case") renderCase(view, id!);
  else if (state.view === "capabilities") renderCapabilities(view, id);
  else if (state.view === "system") renderSystem(view);
  else if (state.view === "service") renderServices(view, id);
  else if (state.view === "issues") renderIssues(view);
  else if (state.view === "logs") { logsSeen = store.logs.length; logsAt = Date.now(); renderLogs(view); }
  render();
  scrollTo(0, 0);
}

function showProblem(err: unknown): void {
  store.failed(err);
  const signedOut = err instanceof SignedOut;
  view.innerHTML = `<section class="sect problem"><h1>${signedOut ? "This browser isn't signed in" : "The dashboard server isn't answering"}</h1>
    <p>${signedOut ? "Run <code>python -m nandi dashboard</code>: it opens this page signed in." : `Start it with <code>python -m nandi dashboard</code>. ${esc((err as Error)?.message || "")}`}</p></section>`;
  $("#state-word")!.textContent = "Unknown";
  $("#state-line")!.textContent = signedOut ? "Sign in to see what Nandi is doing." : "Can't read Nandi's telemetry right now.";
  renderBar();
}

// ---------------------------------------------------------------- Find (Ctrl K)

const ask = $<HTMLDialogElement>("#ask")!, askIn = $<HTMLInputElement>("#ask-input")!, askList = $<HTMLUListElement>("#ask-list")!;
interface AskItem { label: string; hint: string; href: string; keys: string }
let askSel = 0, askShown: AskItem[] = [];
let capNames: string[] = [];

function askItems(): AskItem[] {
  const m = model();
  const items: AskItem[] = [...m.turns].reverse().map(t => ({ label: said(t), hint: `request, ${fmtT(t.start)}${t.ok ? "" : ", no reply"}`, href: `#/trace/${t.trace}`, keys: `${requestText(t) ?? ""} ${t.attrs["nandi.session"] ?? ""} ${t.trace} request turn` }));
  for (const t of m.turns.filter(t => !t.ok && isFinite(t.end))) items.push({ label: "A request ended without a reply", hint: `error, ${fmtT(t.end)}`, href: `#/case/${t.trace}`, keys: "errors error failed interrupted case" });
  for (const i of issuesAt(store.now())) items.push({ label: i.what, hint: "issue", href: "#/issues", keys: "issue problem error warning" });
  for (const s of m.spans.filter(s => s.name === "nandi.tool")) items.push({ label: s.attrs["nandi.tool"], hint: `tool run, ${fmtT(s.start)}`, href: `#/trace/${s.trace}`, keys: `${s.attrs["nandi.tool"]} tool ${s.trace}` });
  for (const c of capNames) items.push({ label: c, hint: "capability", href: `#/capabilities/${encodeURIComponent(c)}`, keys: `${c} capability tool skill` });
  for (const c of m.checks) items.push({ label: checkName(c), hint: "health check", href: `#/system/${c}`, keys: `${c} service health check` });
  items.push(
    { label: "Nandi", hint: "page", href: "#/", keys: "home nandi presence now" },
    { label: "Activity", hint: "page", href: "#/activity", keys: "activity traces requests timeline line" },
    { label: "Capabilities", hint: "page", href: "#/capabilities", keys: "capabilities tools skills" },
    { label: "System", hint: "page", href: "#/system", keys: "system health services processes" },
    { label: "Issues", hint: "page", href: "#/issues", keys: "issues problems errors" },
    { label: "Logs", hint: "page", href: "#/logs", keys: "logs log lines warnings errors" },
  );
  return items;
}
function askRender(): void {
  const q = askIn.value.trim().toLowerCase();
  askShown = askItems().filter(i => !q || (i.label + " " + i.keys).toLowerCase().includes(q)).slice(0, 60);
  askSel = Math.min(askSel, Math.max(0, askShown.length - 1));
  askList.innerHTML = askShown.map((i, n) => `<li role="option" id="ask-${n}" aria-selected="${n === askSel}" data-n="${n}"><span>${esc(i.label)}</span><small>${esc(i.hint)}</small></li>`).join("") || `<li><small>Nothing matches.</small></li>`;
  askIn.setAttribute("aria-activedescendant", askShown.length ? `ask-${askSel}` : "");
  for (const li of askList.querySelectorAll<HTMLElement>("li[data-n]")) li.addEventListener("click", () => askGo(+li.dataset.n!));
  askList.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
}
function askGo(n: number): void { const i = askShown[n]; if (i) { ask.close(); location.hash = i.href; } }
function askOpen(): void {
  askIn.value = "";
  askSel = 0;
  askRender();
  ask.showModal();
  askIn.focus();
  if (!capNames.length) fetch("/api/capabilities", { credentials: "same-origin" }).then(r => (r.ok ? r.json() : null))
    .then(d => { if (d?.capabilities) { capNames = d.capabilities.map((c: { name: string }) => c.name); if (ask.open) askRender(); } }).catch(() => {});
}
$("#ask-open")!.addEventListener("click", askOpen);
askIn.addEventListener("input", () => { askSel = 0; askRender(); });
askIn.addEventListener("keydown", e => {
  if (e.key === "ArrowDown") { askSel = Math.min(askShown.length - 1, askSel + 1); askRender(); e.preventDefault(); }
  if (e.key === "ArrowUp") { askSel = Math.max(0, askSel - 1); askRender(); e.preventDefault(); }
  if (e.key === "Enter") askGo(askSel);
});

// ---------------------------------------------------------------- keyboard

function lookAt(ts: number): void {
  const [lo, hi] = bounds();
  state.t = Math.min(hi, Math.max(lo, ts));
  state.live = state.t >= hi - 0.5;
  render();
}
let goPending = 0;
addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); askOpen(); return; }
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
  const target = e.target as Element;
  if (target.closest?.("input, textarea, select")) return;
  const k = e.key;
  if (Date.now() - goPending < 1200) {
    goPending = 0;
    const to = ({ h: "#/", a: "#/activity", c: "#/capabilities", s: "#/system", l: "#/logs", i: "#/issues" } as Record<string, string>)[k.toLowerCase()];
    if (to) { location.hash = to; return; }
  }
  if (k === "g" || k === "G") { goPending = Date.now(); return; }
  if (k === "/") { e.preventDefault(); askOpen(); return; }
  if (k === "m" || k === "M") { toggleMute(); return; }
  if (k === "t" || k === "T") { const i = $<HTMLInputElement>("#ask-input-nandi")!; if (!i.disabled) { e.preventDefault(); i.focus(); } return; }
  if (k === "?") { $<HTMLDialogElement>("#keys")!.showModal(); return; }
  if (k === "End") { state.live = true; state.range = null; syncZoom(); render(); return; }
  if (k === "Escape") {
    if (state.range) { state.range = null; syncZoom(); render(); }
    else if (state.solo) { state.solo = null; drawLine(); applyHL(); }
    else if (!state.live) { state.live = true; render(); }
    else if (state.view !== "home") location.hash = "#/";
    return;
  }
  if (state.view !== "activity") return;
  const m = model();
  if (k === "ArrowRight" || k === "ArrowLeft") {
    if (target === document.body || target === view || target.closest?.("#line")) { e.preventDefault(); lookAt(state.t + (k === "ArrowRight" ? 1 : -1) * (e.shiftKey ? 30 : 5)); }
  }
  else if (k === "Home") lookAt(bounds()[0]);
  else if (k === "n" || k === "N") { const n = m.moments.find(x => x > state.t + 0.5); if (n != null) lookAt(n); }
  else if (k === "p" || k === "P") { const p = m.moments.filter(x => x < state.t - 0.5).pop(); if (p != null) lookAt(p); }
  else if (k === "1" || k === "2" || k === "3") { state.zoom = [120, 300, 0][+k - 1]; state.range = null; syncZoom(); render(); }
});
$("#keys-open")!.addEventListener("click", () => $<HTMLDialogElement>("#keys")!.showModal());

// One listener links everything on Activity: whatever carries a data-trace lights up its request everywhere.
view.addEventListener("mouseover", e => { if (state.view === "activity") setHL((e.target as Element).closest?.<HTMLElement>("[data-trace]")?.dataset.trace || null); });
view.addEventListener("mouseleave", () => { if (state.view === "activity") setHL(null); });

// ---------------------------------------------------------------- start

mountPresence(render);
addEventListener("hashchange", route);
let rz: number | undefined;
addEventListener("resize", () => { clearTimeout(rz); rz = window.setTimeout(render, 120); });
store.onChange(render);
setInterval(render, 1000);   // running things count up; "N s ago" ages
const saved = +(localStorage.getItem("nandi.dashboard.window") || 60);
store.load([15, 60, 360, 1440].includes(saved) ? saved : 60).then(route).catch(showProblem);
renderBar();
