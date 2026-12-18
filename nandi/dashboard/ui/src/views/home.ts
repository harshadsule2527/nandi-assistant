// Home, as an instrument (concept C, approved 2026-12-16): Nandi's hologram inside the dial of
// its last 40 seconds (the presence column, rings.ts), four readouts at the corners, and the
// conversation as subtitles under it. Every number is measured; what isn't reported says so.
//
//   System  the health checks, one bar each, and which Nandi processes run
//   Brain   the models Ollama holds in memory and how much is on the GPU; the machine's load
//   Today   requests by hour, failures (an interruption isn't one), the typical first word
//   Voice   the microphone as voice reports it, its live level, and what the ring colours mean

import { store } from "../store";
import { model, healthAt, checkName, requestText, modelNames } from "../model";
import { micAt } from "../live";
import { lastExchange } from "../presence";
import { voice } from "../voice";
import { RING_HEX } from "../rings";
import { $, esc, api, fmtAgo, fmtHM, fmtDur, LANES, LANE_NAMES } from "../util";

interface Summary {
  store: string; day_start: number; now: number; hour?: number; requests: number; failed: number; interrupted: number;
  by_hour: number[]; failed_by_hour: number[]; first_word_p50_ms: number | null; first_word_p90_ms: number | null;
  models: { name: string; vram_mb: number; size_mb?: number; on_gpu_percent?: number }[];
  models_ts?: number; system: Record<string, number>;
  voice_outcome?: { kind: string; ts: number; vad_ms?: number; rms?: number; transcript_len?: number; score?: number } | null;
}

// Why Nandi did or didn't answer the latest speech (nandi/voice/diagnostics.py LABELS).
export const OUTCOME_TEXT: Record<string, string> = {
  no_speech: "No speech heard", empty_transcript: "Speech heard, no words recognised",
  no_wake_phrase: "Words heard, but no wake phrase", speaker_below_threshold: "Voice not recognised as yours",
  muted: "Microphone muted", device_stalled: "Microphone stopped sending sound",
  unsupported_language: "Language not understood", woke: "Woke up",
};

export function outcomeLine(o: Summary["voice_outcome"] | undefined, now: number): string {
  if (!o) return "Why Nandi last did or didn't answer: Unknown (nothing reported yet).";
  const bits = [o.score != null && `voice score ${o.score}`, o.vad_ms != null && `${Math.round(o.vad_ms)} ms of speech`].filter(Boolean).join(", ");
  return `Last voice outcome ${fmtAgo(now - o.ts)}: ${OUTCOME_TEXT[o.kind] ?? "Unknown"}${bits ? ` (${bits})` : ""}.`;
}
let summary: Summary | null = null;
let summaryErr = "";
let summaryAt = 0;
let summaryVersion = -1;

const STATUS_HEX: Record<string, string> = { ok: "#2fbf5b", warn: "#fbb315", fail: "#ff5a3d", unknown: "#4b5478" };

export function renderHomeShell(view: HTMLElement): void {
  view.innerHTML = `
  <section class="read tl" aria-labelledby="r-sys"><h2 id="r-sys"><a href="#/system">System</a></h2><div id="r-sys-body"></div></section>
  <section class="read tr" aria-labelledby="r-brain"><h2 id="r-brain"><a href="#/system/ollama">Brain</a></h2><div id="r-brain-body"></div></section>
  <section class="read bl" aria-labelledby="r-today"><h2 id="r-today"><a href="#/activity">Today</a></h2><div id="r-today-body"></div></section>
  <section class="read br" aria-labelledby="r-voice"><h2 id="r-voice">Voice</h2><div id="r-voice-body"></div>
    <div class="meter r-meter" id="r-meter" role="meter" aria-label="Your voice, as Nandi hears it" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0" hidden><i></i></div>
    <ul class="lanes-key" aria-label="What the rings show, outside in">${LANES.map(l => `<li style="--lc:${RING_HEX[l]}">${LANE_NAMES[l]}</li>`).join("")}</ul></section>`;
  loadSummary(true);
}

// Levels arrive about ten times a second: straight to the corner meter, no redraw.
voice.onChange(v => {
  const m = $("#r-meter");
  if (!m) return;
  m.hidden = !v.available || !!v.muted;
  m.style.setProperty("--lv", String(v.mic ?? 0));
  m.setAttribute("aria-valuenow", String(Math.round((v.mic ?? 0) * 100)));
});

function loadSummary(force = false): void {
  // Every 30 s, and soon after something new arrives (at most every 5 s).
  const due = Date.now() - summaryAt > (store.version !== summaryVersion ? 5000 : 30000);
  if (!force && !due) return;
  summaryAt = Date.now();
  summaryVersion = store.version;
  api<Summary>("/api/summary").then(s => { summary = s; summaryErr = ""; tickHome(); })
    .catch(err => { summaryErr = (err as Error).message; tickHome(); });
}

export function tickHome(): void {
  const now = store.now();
  set("#r-sys-body", systemHtml(now));
  set("#r-brain-body", brainHtml(now));
  set("#r-today-body", todayHtml());
  set("#r-voice-body", voiceHtml(now));
  renderSubs(now);
  loadSummary();
}

function set(sel: string, html: string): void {
  const box = $(sel);
  if (box && box.innerHTML !== html) box.innerHTML = html;
}

// ---------------------------------------------------------------- System

function systemHtml(now: number): string {
  const h = healthAt(now), names = Object.keys(h);
  if (!names.length) return `<p class="big">–</p><p>No health check has run in the loaded window. They run every ${Math.round(store.intervalSecs / 60)} minutes while Nandi runs.</p>`;
  const ok = names.filter(n => h[n].status === "ok").length;
  const bad = names.filter(n => h[n].status === "fail" || h[n].status === "warn");
  const unknown = names.filter(n => h[n].status === "unknown");
  const bars = names.map(n => `<a href="#/system/${esc(n)}" style="--c:${STATUS_HEX[h[n].status] || STATUS_HEX.unknown}" title="${esc(checkName(n))}: ${esc(h[n].detail)}"><span class="vh">${esc(checkName(n))}</span></a>`).join("");
  const procs = store.processes.filter(p => p.state !== "stopped");
  const procLine = procs.length ? procs.map(p => `${esc(p.service.replace(/^nandi-/, "").replace("voice-pipecat", "voice"))} ${p.state === "running" ? `since ${fmtHM(p.started)}` : "not responding"}`).join(" · ") : "No Nandi process is running.";
  const what = bad.length ? `<p class="warn">${bad.map(n => `<a href="#/system/${esc(n)}">${esc(checkName(n))}</a>: ${esc(h[n].detail)}`).join("<br>")}</p>`
    : unknown.length ? `<p>${unknown.map(n => esc(checkName(n))).join(", ")}: no recent result.</p>` : `<p>Every check passes.</p>`;
  return `<p class="big">${ok}<small>of ${names.length} checks pass</small></p><div class="checks">${bars}</div>${what}<p class="quiet">${procLine}</p>`;
}

// ---------------------------------------------------------------- Brain

const gb = (mb: number) => `${(mb / 1024).toFixed(1)}`;

function brainHtml(now: number): string {
  if (!summary) return summaryErr ? `<p>Couldn't read the numbers: ${esc(summaryErr)}</p>` : `<p class="quiet">Reading…</p>`;
  const sys = summary.system;
  const load = [sys.system_cpu_percent != null && `CPU ${Math.round(sys.system_cpu_percent)}%`,
    sys.system_ram_percent != null && `RAM ${Math.round(sys.system_ram_percent)}%`,
    sys.gpu_mem_percent != null && `GPU memory ${Math.round(sys.gpu_mem_percent)}%`].filter(Boolean).join(" · ");
  const names = modelNames();
  if (!summary.models.length) {
    const when = summary.models_ts ? "" : " (no recent sample from Ollama)";
    return `<p class="big">0<small>models in memory${when}</small></p><p>The next request loads ${esc(names.fg || "the everyday model")}, which takes a few seconds.</p>${load ? `<p class="quiet">${load}</p>` : ""}`;
  }
  const total = summary.models.reduce((a, m) => a + (m.vram_mb || 0), 0);
  const rows = summary.models.map(m => `<li><b>${esc(m.name)}</b><span>${gb(m.vram_mb)} GB${m.on_gpu_percent != null ? `, ${Math.round(m.on_gpu_percent)}% on the GPU` : ""}</span></li>`).join("");
  const age = summary.models_ts ? `<p class="quiet">Checked ${fmtAgo(now - summary.models_ts)}${load ? ` · ${load}` : ""}</p>` : "";
  return `<p class="big">${gb(total)}<small>GB of models on the GPU</small></p><ul class="models">${rows}</ul>${age}`;
}

// ---------------------------------------------------------------- Today

function todayHtml(): string {
  if (!summary) return summaryErr ? `<p>Couldn't read today's numbers: ${esc(summaryErr)}</p>` : `<p class="quiet">Reading…</p>`;
  // The hour by Nandi's clock (the hours are counted there), not this browser's time zone.
  const s = summary, hourNow = s.hour ?? new Date(s.now * 1000).getHours();
  const max = Math.max(1, ...s.by_hour);
  const bars = s.by_hour.slice(0, hourNow + 1).map((n, h) => {
    const f = s.failed_by_hour[h];
    return `<i style="--h:${(n / max).toFixed(3)};--f:${(f / Math.max(1, n)).toFixed(3)}" title="${String(h).padStart(2, "0")}:00: ${n} request${n === 1 ? "" : "s"}${f ? `, ${f} failed` : ""}"></i>`;
  }).join("");
  const failed = s.failed ? `<a href="#/issues" class="bad">${s.failed} failed</a>` : "none failed";
  // Cut short: speech arrived while Nandi answered (you, or the TV), so it stopped. Not a failure.
  const extra = s.interrupted ? ` · <span title="Speech arrived while Nandi was answering, so it stopped (barge-in). Not counted as failed.">${s.interrupted} cut short</span>` : "";
  const fw = s.first_word_p50_ms != null ? `First word in ${fmtDur(s.first_word_p50_ms)} typically, ${fmtDur(s.first_word_p90_ms)} at the slowest tenth.` : "No timed request yet today.";
  return `<p class="big">${s.requests}<small>request${s.requests === 1 ? "" : "s"}</small></p><p>${failed}${extra}</p>
    <div class="hours" aria-label="Requests by hour today">${bars}</div><p class="axis"><span>00:00</span><span>${String(hourNow).padStart(2, "0")}:00</span></p><p>${fw}</p>`;
}

// ---------------------------------------------------------------- Voice

function voiceHtml(now: number): string {
  const mic = micAt(now);
  const word = { listening: "On", muted: "Muted", lost: "Lost", off: "Off", unknown: "Unknown" }[mic.state];
  const heard = [...model().spans].reverse().find(s => s.name === "stt" && isFinite(s.end));
  const last = heard ? `Last heard ${fmtAgo(now - heard.end)}: “${esc(String(heard.attrs.transcript || "").slice(0, 60))}”` : "Nothing heard in the loaded window.";
  return `<p class="big" data-mic="${mic.state}">${word}<small>microphone</small></p><p>${esc(mic.text)}</p><p class="quiet">${last}</p><p class="quiet" id="r-outcome">${esc(outcomeLine(summary?.voice_outcome, now))}</p>`;
}

// ---------------------------------------------------------------- subtitles: the last exchange

function renderSubs(now: number): void {
  const you = $("#sub-you"), nandi = $("#sub-nandi"), box = $("#subs");
  if (!you || !nandi || !box) return;
  const m = model();
  const turn = [...m.turns].reverse().find(t => t.start <= now);
  const typed = lastExchange();
  let said = "", reply = "";
  if (typed && (!turn || typed.at >= turn.start - 1)) {
    said = typed.you;
    reply = typed.reply ?? (typed.error ? `Not sent: ${typed.error}` : "…");
  } else if (turn) {
    said = String(requestText(turn) || "");
    const tts = m.replyOf(turn);
    // A spoken reply's words are kept (the speech span); a typed one's aren't, so say what is known.
    reply = tts ? String(tts.attrs.text || "") : !isFinite(turn.end) ? "…"
      : turn.ok ? `Answered in ${fmtDur(turn.dur)}${turn.attrs["nandi.tool"] ? `, with ${turn.attrs["nandi.tool"]}` : ""} (typed in another window, so its words aren't shown here).`
      : "This request ended without a reply.";
    nandi.classList.toggle("note", !tts);
  }
  box.hidden = !said && !reply;
  if (you.textContent !== said) you.textContent = said;
  if (nandi.textContent !== reply) nandi.textContent = reply;
}
