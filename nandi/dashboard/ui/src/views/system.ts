// System: everything Nandi relies on, grouped by what it's for, each with its state, when it
// was last checked, what it affects and what to do. Issues: every current problem with what
// happened, where, when, the impact, any automatic recovery and the fix.

import { store } from "../store";
import { componentsAt, issuesAt, healthMark, type Health } from "../live";
import { getProbe } from "../presence";
import { $, esc, fmtAgo, fmtWhen } from "../util";

export function renderSystem(view: HTMLElement): void {
  view.innerHTML = `<div class="page-head"><div><h1>System</h1><p>Everything Nandi relies on, from its own health checks, process heartbeats and recent work. Nothing here is assumed: what isn't reported says Unknown.</p></div></div>
    <div id="sys-summary"></div><div id="sys-groups"></div>
    <section class="sect" aria-labelledby="key-h"><h2 id="key-h">What the states mean</h2>
      <dl class="kv legend-kv">
        <dt>${healthMark("healthy")}</dt><dd>Working, as of its last check or heartbeat.</dd>
        <dt>${healthMark("degraded")}</dt><dd>Working, but something is off (a warning, a slow or failed recent call).</dd>
        <dt>${healthMark("unavailable")}</dt><dd>Not working or not running. The fix says how to bring it back.</dd>
        <dt>${healthMark("connecting")}</dt><dd>Being checked or reconnected right now.</dd>
        <dt>${healthMark("unknown")}</dt><dd>No recent result. Health checks run every ${Math.round(store.intervalSecs / 60)} minutes while Nandi runs; a result older than two runs counts as unknown.</dd>
      </dl></section>`;
  tickSystem();
}

export function tickSystem(): void {
  const groups = $("#sys-groups"), summary = $("#sys-summary");
  if (!groups || !summary) return;
  const now = store.now();
  const comps = componentsAt(now, getProbe());
  const count = (h: Health) => comps.filter(c => c.health === h).length;
  const bad = count("unavailable"), warn = count("degraded"), unk = count("unknown");
  const sum = `<p class="sys-sum">${bad ? `<b class="bad">${bad} unavailable</b>` : "<b class=\"good\">Nothing is unavailable</b>"}${warn ? `, ${warn} degraded` : ""}${unk ? `, ${unk} unknown` : ""}. ${comps.length - bad - warn - unk} of ${comps.length} healthy.</p>`;
  if (summary.innerHTML !== sum) summary.innerHTML = sum;
  const html = [...new Set(comps.map(c => c.group))].map(g => `<section class="sect sys-grp"><h2>${esc(g)}</h2>
    <table class="sys"><thead><tr><th>Part</th><th>State</th><th>What it says</th><th>Affects</th><th>Checked</th></tr></thead><tbody>
    ${comps.filter(c => c.group === g).map(c => `<tr data-h="${c.health}">
      <td>${c.href ? `<a href="${esc(c.href)}">${esc(c.name)}</a>` : esc(c.name)}</td><td>${healthMark(c.health, c.word)}</td>
      <td>${esc(c.sentence)}${c.fix ? `<p class="fix-line">${c.fix}</p>` : ""}</td>
      <td class="dim">${esc(c.affects)}</td><td class="num dim">${c.checked ? fmtAgo(now - c.checked) : "–"}</td></tr>`).join("")}
    </tbody></table></section>`).join("");
  if (groups.innerHTML !== html) groups.innerHTML = html;
}

export function renderIssues(view: HTMLElement): void {
  view.innerHTML = `<div class="page-head"><div><h1>Issues</h1><p>What's wrong now, from health checks, heartbeats and Nandi's own events. Each says what it affects and what to do.</p></div></div><div id="issues"></div>`;
  tickIssues();
}

export function tickIssues(): void {
  const box = $("#issues");
  if (!box) return;
  const now = store.now(), list = issuesAt(now);
  const html = list.length ? `<ol class="issues">${list.map(i => `<li class="issue" data-sev="${i.severity}">
      <div class="issue-head">${healthMark(i.severity === "critical" ? "unavailable" : "degraded", i.severity === "critical" ? "Needs attention" : "Warning")}
        <span class="where">${esc(i.where)}</span><span class="when">${fmtWhen(i.when, now)}, ${fmtAgo(now - i.when)}</span></div>
      <p class="what">${esc(i.what)}</p>
      <dl class="kv"><dt>Impact</dt><dd>${esc(i.impact)}</dd>
        <dt>Recovery</dt><dd>${i.recovery ? esc(i.recovery) : "Nothing automatic is under way."}</dd>
        <dt>What to do</dt><dd>${i.fix}</dd></dl>
      ${i.href ? `<a class="more" href="${esc(i.href)}">${i.href.startsWith("#/case/") ? "See what happened" : "See its history"}</a>` : ""}</li>`).join("")}</ol>`
    : !store.processes.some(p => p.state === "running")
    ? `<section class="sect"><p class="all-clear">${healthMark("unknown", "Nandi is stopped")} No Nandi process is running, and every one that ran stopped cleanly. Start it with <code>python -m nandi start</code>.</p></section>`
    : `<section class="sect"><p class="all-clear">${healthMark("healthy", "No issues")} Every health check that has a recent result passes, every running process is answering, and nothing has failed just now.</p></section>`;
  if (box.innerHTML !== html) box.innerHTML = html;
}
