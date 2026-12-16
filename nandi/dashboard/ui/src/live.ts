// What Nandi is doing, what it depends on and what's wrong: all derived from real telemetry
// (spans, span starts, health checks, process heartbeats, events, logs) and the dashboard's own
// link. Anything not reported is "Unknown", never assumed healthy.

import { store, type Proc } from "./store";
import { model, healthAt, said, JOB, checkName, modelNames } from "./model";
import type { HoloState } from "./holo";
import { voice as voiceLink } from "./voice";
import { esc, fmtT, fmtHM, fmtAgo, fmtDur, quote } from "./util";

// ---------------------------------------------------------------- the assistant's state

export interface Presence {
  holo: HoloState;
  offline: boolean;
  word: string;          // Resting, Listening, Thinking, Working, Speaking, Needs attention, Not running
  line: string;          // one sentence (HTML) on what it is doing now
  since: number | null;
  trace: string | null;
  colour: string;
}

export const STATE_COLOUR: Record<string, string> = {
  rest: "#9AA3C2", wake: "#E9ECF8", listen: "#FF6FA8", think: "#5AA8FF", tool: "#3FF0C8", speak: "#B3A4FF", error: "#FF5A3D", offline: "#646E91",
};

const alive = (): Proc[] => store.processes.filter(p => p.state === "running");
const voiceProc = (): Proc | undefined => store.processes.find(p => p.service.includes("voice") && p.state !== "stopped");

export function presenceAt(t: number, live: boolean): Presence {
  const m = model();
  const at = <T extends { start: number; end: number }>(s: T) => s.start <= t && s.end > t;
  const tool = m.spans.find(s => s.name === "nandi.tool" && at(s));
  if (tool) return { holo: "tool", offline: false, word: "Working", line: `Running <b>${esc(tool.attrs["nandi.tool"])}</b>${turnPart(m.turnOf(tool))}.`, since: tool.start, trace: m.turnOf(tool), colour: STATE_COLOUR.tool };
  const tts = m.spans.find(s => s.name === "tts" && at(s));
  if (tts && tts.wake_ack) return { holo: "wake", offline: false, word: "Heard its name", line: "Answering to its name. Say what you need.", since: tts.start, trace: tts.trace, colour: STATE_COLOUR.wake };
  if (tts) return { holo: "speak", offline: false, word: "Speaking", line: `Saying ${esc(quote(String(tts.attrs.text || "…").slice(0, 140)))}`, since: tts.start, trace: m.turnOf(tts) || tts.trace, colour: STATE_COLOUR.speak };
  const turn = [...m.turns].reverse().find(at);
  if (turn) {
    const mc = m.kidsOf(turn.trace).find(s => s.name === "nandi.model" && at(s));
    const fc = mc?.attrs["nandi.first_chunk_ms"];
    const waiting = mc && (fc == null ? mc.running : t < mc.start + fc / 1000);
    const what = mc ? (waiting ? `waiting ${Math.max(1, Math.round(t - mc.start))} s for ${esc(mc.attrs["nandi.model"])}'s first word` : `writing the answer with ${esc(mc.attrs["nandi.model"])}`) : "working out what to do";
    return { holo: "think", offline: false, word: "Thinking", line: `About ${esc(said(turn))}: ${what}.`, since: turn.start, trace: turn.trace, colour: STATE_COLOUR.think };
  }
  const stt = m.spans.find(s => s.name === "stt" && at(s));
  if (stt) return { holo: "listen", offline: false, word: "Listening", line: "Hearing you and turning your words into text.", since: stt.start, trace: stt.trace, colour: STATE_COLOUR.listen };
  // Just woken: it waits a few seconds for the request.
  const ack = [...m.spans].reverse().find(s => s.name === "tts" && s.wake_ack && s.end <= t && t - s.end < 6);
  if (ack && !m.turns.some(x => x.start > ack.start && x.start <= t)) return { holo: "listen", offline: false, word: "Listening", line: "Woken by its name, waiting for your request.", since: ack.end, trace: ack.trace, colour: STATE_COLOUR.listen };
  const bg = m.segs.find(s => s.bg && at(s));
  if (live && !alive().length) {
    const ends = m.spans.filter(s => isFinite(s.end)).map(s => s.end);
    const last = ends.length ? Math.max(...ends) : null;
    return { holo: "rest", offline: true, word: "Not running", line: `No Nandi process is running${last ? `. Last active ${fmtAgo(store.now() - last)}, at ${fmtHM(last)}` : ""}. Start it with <code>python -m nandi start</code>.`, since: last, trace: null, colour: STATE_COLOUR.offline };
  }
  const blocking = issuesAt(t).find(i => i.severity === "critical");
  const failed = [...m.turns].reverse().find(x => !x.ok && isFinite(x.end) && x.end <= t && t - x.end < 8);
  if (failed) return { holo: "error", offline: false, word: "A request failed", line: `${esc(said(failed))} ended without a reply. <a href="#/case/${esc(failed.trace)}">See what happened</a>.`, since: failed.end, trace: failed.trace, colour: STATE_COLOUR.error };
  if (blocking) return { holo: "error", offline: false, word: "Needs attention", line: `${esc(blocking.what)} <a href="#/issues">What to do</a>.`, since: blocking.when, trace: null, colour: STATE_COLOUR.error };
  if (micAt(t).state === "muted") return { holo: "rest", offline: false, word: "Muted", line: "The microphone is muted, so Nandi can't hear you. Type below, or unmute it.", since: voiceLink.state.muted_at ?? null, trace: null, colour: STATE_COLOUR.rest };
  if (bg) return { holo: "rest", offline: false, word: "Resting", line: `Idle for you. In the background, the ${esc((JOB[bg.name] || "background job").toLowerCase())} is using ${esc(bg.attrs["nandi.model"])}.`, since: bg.start, trace: bg.trace, colour: STATE_COLOUR.rest };
  const voice = voiceProc();
  return { holo: "rest", offline: false, word: "Resting", line: voice && voice.state === "running" ? "Listening for its name. Say “Nandi” to wake it, or type below." : "Ready. Type below; voice isn't running.", since: null, trace: null, colour: STATE_COLOUR.rest };
}

function turnPart(trace: string | null): string {
  if (!trace) return "";
  const t = model().turns.find(x => x.trace === trace);
  return t ? ` for ${esc(said(t))}` : "";
}

// ---------------------------------------------------------------- the microphone

export interface Mic { state: "listening" | "muted" | "lost" | "off" | "unknown"; text: string }

export function micAt(t: number): Mic {
  const voice = voiceProc();
  const evs = store.events.filter(e => (e.kind === "mic.lost" || e.kind === "mic.reopened") && e.ts <= t);
  const lastEv = evs[evs.length - 1];
  if (!voice) return { state: "off", text: "Voice isn't running, so the microphone is off. Start it with python -m nandi voice." };
  if (voice.state === "not responding") return { state: "unknown", text: `The voice process stopped answering ${fmtAgo(store.now() - voice.heartbeat)}.` };
  if (lastEv?.kind === "mic.lost") return { state: "lost", text: `Microphone lost at ${fmtT(lastEv.ts)}. Nandi is trying to reopen it.` };
  // The mute comes from the voice process's own report (voice.ts), never from a click here.
  const v = voiceLink.state;
  if (v.available && v.muted)
    return { state: "muted", text: `Microphone muted${v.muted_at ? ` at ${fmtHM(v.muted_at)}` : ""}${v.muted_by ? ` from the ${v.muted_by}` : ""}. Nandi hears nothing.` };
  return { state: "listening", text: lastEv ? `Microphone on, reopened at ${fmtT(lastEv.ts)}. Listening for “Nandi”.` : "Microphone on. Listening for “Nandi”." };
}

// ---------------------------------------------------------------- issues: what's wrong, and what to do

export interface Issue {
  id: string;
  severity: "critical" | "warning";
  what: string;          // plain sentence
  where: string;         // the component
  when: number;
  impact: string;
  recovery: string | null;   // automatic recovery seen in the log, if any
  fix: string;           // what the person can do (may contain <code>)
  href?: string;
}

const CHECK_HELP: Record<string, { impact: string; fix: string; critical: boolean }> = {
  ollama: { critical: true, impact: "Nandi can't think: requests get no reply or use the offline fallback.", fix: "Start Ollama (<code>ollama serve</code>) and check it answers at http://localhost:11434. Nandi also restarts it on its own." },
  database: { critical: true, impact: "Memory, reminders and the audit log can't be read or saved.", fix: "Close anything holding <code>data/nandi.db</code> open, check the disk has space, then run <code>python -m nandi health</code>." },
  disk: { critical: false, impact: "Logs, memory and snapshots may stop being saved.", fix: "Free space on the drive that holds Nandi's <code>data</code> folder." },
  mcp: { critical: false, impact: "The tools from that MCP server aren't available.", fix: "Run <code>python -m nandi mcp</code> to see which server fails to start and why." },
  config: { critical: false, impact: "A setting Nandi needs is missing or invalid; the part that uses it may not work.", fix: "Fix the file named in the detail, then run <code>python -m nandi health</code>." },
  components: { critical: false, impact: "One of Nandi's supervised parts stopped.", fix: "Nandi restarts supervised parts itself. If this stays, open Logs filtered to errors." },
  latency: { critical: false, impact: "Replies are slower than they should be.", fix: "Check Activity: a background job or the heavy model often shares Ollama at the same time." },
  turn_errors: { critical: false, impact: "Several requests failed recently.", fix: "Open Activity to see which requests failed and why." },
};

export function issuesAt(t: number): Issue[] {
  const out: Issue[] = [];
  const h = healthAt(t);
  for (const [name, r] of Object.entries(h)) {
    const st = r.status;
    if (st !== "fail" && st !== "warn") continue;
    const help = CHECK_HELP[name] || { critical: false, impact: "Something Nandi depends on isn't working.", fix: "Run <code>python -m nandi health</code> for details." };
    out.push({ id: `check:${name}`, severity: st === "fail" && help.critical ? "critical" : "warning", where: checkName(name),
      what: `${checkName(name)} ${st === "fail" ? "is failing" : "has a warning"}: ${r.detail}.`, when: r.ts ?? t, impact: help.impact,
      recovery: recoveryFor(name, r.ts ?? t), fix: help.fix, href: `#/system/${name}` });
  }
  for (const p of store.processes.filter(p => p.state === "not responding"))
    out.push({ id: `proc:${p.id}`, severity: "critical", where: p.service, what: `${p.service} stopped answering: its last heartbeat was ${fmtAgo(store.now() - p.heartbeat)}.`, when: p.heartbeat,
      impact: p.service.includes("voice") ? "Voice requests won't be heard or answered." : "What that process runs (requests, reminders, background jobs) isn't happening.",
      recovery: null, fix: "If it was started with <code>python -m nandi start</code>, it restarts on its own. Otherwise stop it and start it again.", href: "#/system" });
  const mic = micAt(t);
  if (mic.state === "lost") {
    const ev = [...store.events].reverse().find(e => e.kind === "mic.lost")!;
    out.push({ id: "mic", severity: "critical", where: "Microphone", what: "The microphone was lost.", when: ev.ts, impact: "Nandi can't hear you until it comes back.",
      recovery: "Nandi is trying to reopen the microphone and speakers.", fix: "Check the microphone is plugged in and not used exclusively by another app.", href: "#/system" });
  }
  const fb = [...store.events].reverse().find(e => e.kind === "model.fallback" || e.kind === "model.back");
  if (fb?.kind === "model.fallback" && fb.ts <= t)
    out.push({ id: "model", severity: "warning", where: `Model ${fb.name}`, what: `${fb.name} isn't answering, so Nandi is using its fallback model.`, when: fb.ts,
      impact: "Replies may be simpler or slower.", recovery: "Nandi switches back as soon as the model answers.", fix: "Check Ollama and that the model is pulled (<code>ollama list</code>).", href: "#/system" });
  // Requests that failed recently: you got no reply, so say so until it's old news.
  for (const tr of model().turns.filter(x => !x.ok && isFinite(x.end) && x.end <= t && t - x.end < 900).slice(-3))
    out.push({ id: `turn:${tr.trace}`, severity: "warning", where: "A request", what: `${said(tr)} ended without a reply.`, when: tr.end,
      impact: "That request got no answer; anything it was meant to do didn't happen.", recovery: null,
      fix: "Open it to see which step failed and why, then ask again.", href: `#/case/${tr.trace}` });
  if (store.storeState === "locked")
    out.push({ id: "store", severity: "warning", where: "Telemetry store", what: "The telemetry store is locked, so this page may be behind.", when: store.now(), impact: "What you see here may be a few seconds old.", recovery: "The dashboard retries every few seconds.", fix: "Usually clears by itself." });
  if (store.link === "polling" || store.link === "reconnecting")
    out.push({ id: "link", severity: "warning", where: "Dashboard connection", what: store.link === "polling" ? "The live connection to the dashboard server dropped." : "Reconnecting to the dashboard server.", when: store.now(),
      impact: "This page updates every 15 s instead of instantly.", recovery: "The page keeps retrying.", fix: "If it stays, check <code>python -m nandi dashboard</code> is still running." });
  return out.sort((a, b) => (a.severity === b.severity ? b.when - a.when : a.severity === "critical" ? -1 : 1));
}

/** Automatic recovery the log shows for a failing check, if any. */
function recoveryFor(name: string, since: number): string | null {
  if (name === "ollama") {
    const started = [...store.logs].reverse().find(l => /Ollama wasn't running: started it/.test(l.msg) && l.ts >= since - 120);
    const up = [...store.logs].reverse().find(l => /Ollama is up/.test(l.msg) && l.ts >= since - 120);
    if (up) return `Ollama answered again at ${fmtT(up.ts)}; the next check will confirm.`;
    if (started) return `Nandi started Ollama at ${fmtT(started.ts)} and is waiting for it.`;
  }
  return null;
}

// ---------------------------------------------------------------- what Nandi depends on

export type Health = "healthy" | "degraded" | "unavailable" | "connecting" | "unknown";
export interface Component { id: string; group: string; name: string; health: Health; word?: string; sentence: string; checked: number | null; affects: string; fix?: string; href?: string }
export interface ServiceProbe { url: string; reachable: boolean; backend?: string; error?: string; checked: number }

const fromCheck = (st: string): Health => (st === "ok" ? "healthy" : st === "warn" ? "degraded" : st === "fail" ? "unavailable" : "unknown");

export function componentsAt(t: number, probe: ServiceProbe | null): Component[] {
  const h = healthAt(t), m = model(), now = store.now();
  const check = (id: string, group: string, affects: string): Component => {
    const r = h[id];
    if (!r) return { id, group, name: checkName(id), health: "unknown", sentence: "No health check result in the loaded window.", checked: null, affects, href: `#/system/${id}` };
    const hl = fromCheck(r.status);
    return { id, group, name: checkName(id), health: hl, sentence: r.detail, checked: r.ts ?? null, affects, fix: hl === "healthy" ? undefined : CHECK_HELP[id]?.fix, href: `#/system/${id}` };
  };
  const proc = (match: (p: Proc) => boolean, id: string, group: string, name: string, affects: string, absent: string): Component => {
    const p = store.processes.find(x => match(x) && x.state !== "stopped") || store.processes.find(match);
    if (!p) return { id, group, name, health: "unavailable", sentence: absent, checked: null, affects };
    const hl: Health = p.state === "running" ? "healthy" : p.state === "not responding" ? "unavailable" : "unavailable";
    const sentence = p.state === "running" ? `Running since ${fmtHM(p.started)} (pid ${p.pid}), heartbeat ${fmtAgo(now - p.heartbeat)}.`
      : p.state === "not responding" ? `Not responding: last heartbeat ${fmtAgo(now - p.heartbeat)}.`
      : p.stopped ? `Stopped ${fmtAgo(now - p.stopped)}.` : `Stopped: its last heartbeat was ${fmtAgo(now - p.heartbeat)}.`;
    return { id, group, name, health: hl, sentence, checked: p.heartbeat, affects };
  };
  const lastOf = (name: string) => [...m.spans].reverse().find(s => s.name === name && isFinite(s.end));
  const stt = lastOf("stt"), tts = lastOf("tts");
  const voiceUp = alive().some(p => p.service.includes("voice"));
  const mic = micAt(t);
  const names = modelNames();
  const calls = m.modelCalls.filter(s => isFinite(s.end));
  const lastCall = calls[calls.length - 1];
  const linkHealth: Health = store.link === "live" ? "healthy" : store.link === "connecting" ? "connecting" : store.link === "reconnecting" ? "connecting" : "unavailable";
  const out: Component[] = [
    proc(p => p.service === "nandi-serve", "serve", "Conversation", "Nandi service", "Typing to Nandi from here, and other apps that talk to Nandi.", "Not running. Start it with python -m nandi serve (or python -m nandi start --no-voice)."),
    probe ? { id: "api", group: "Conversation", name: "Service API", health: probe.reachable ? "healthy" : "unavailable", sentence: probe.reachable ? `Answering at ${probe.url}${probe.backend ? `, model backend ${probe.backend}` : ""}.` : `Not answering at ${probe.url}${probe.error ? `: ${probe.error}` : ""}.`, checked: probe.checked, affects: "The command box on this page." }
      : { id: "api", group: "Conversation", name: "Service API", health: "connecting", sentence: "Checking…", checked: null, affects: "The command box on this page." },
    check("ollama", "Conversation", "Every reply: Ollama runs the models."),
    { id: "models", group: "Conversation", name: "Models", health: !lastCall ? "unknown" : lastCall.ok ? "healthy" : "degraded",
      sentence: !lastCall ? "No model call in the loaded window." : `${[names.fg && `${names.fg} for requests`, names.bg && `${names.bg} for background jobs`].filter(Boolean).join(", ")}. Last call ${fmtAgo(now - lastCall.end)}${lastCall.ok ? "" : `, failed: ${lastCall.error}`}.`,
      checked: lastCall?.end ?? null, affects: "Answers and background jobs." },
    proc(p => p.service.includes("voice"), "voice", "Voice", "Voice process", "Talking to Nandi out loud.", "Not running. Start it with python -m nandi voice."),
    { id: "mic", group: "Voice", name: "Microphone", health: mic.state === "listening" ? "healthy" : mic.state === "muted" ? "degraded" : mic.state === "lost" || mic.state === "off" ? "unavailable" : "unknown",
      word: mic.state === "muted" ? "Muted" : undefined, sentence: mic.text, checked: null, affects: "Hearing the wake word and your requests.",
      fix: mic.state === "muted" ? "Unmute it under the hologram, or run <code>python -m nandi mic on</code>." : undefined },
    voiceUp ? { id: "voicectl", group: "Voice", name: "Levels and mute", health: voiceLink.state.available ? "healthy" : voiceLink.state.reason === "connecting" ? "connecting" : "degraded",
      sentence: voiceLink.state.available ? "Voice reports its sound levels and mute to this page." : `Voice is running, but ${voiceLink.state.reason === "voice isn't running" ? "it hasn't opened its control channel" : "its control channel isn't answering"}. The hologram draws its rhythm instead of the real sound, and muting from here won't work.`,
      checked: voiceLink.state.ts ?? null, affects: "The live sound on the hologram and the mute switch.",
      fix: voiceLink.state.available ? undefined : "Restart voice (it needs <code>[voice] control = true</code>, the default)." }
      : { id: "voicectl", group: "Voice", name: "Levels and mute", health: "unavailable", sentence: "Voice isn't running.", checked: null, affects: "The live sound on the hologram and the mute switch." },
    { id: "stt", group: "Voice", name: "Speech recognition", health: !voiceUp && !stt ? "unknown" : stt ? (stt.ok ? "healthy" : "degraded") : "unknown",
      sentence: stt ? `Last turned speech into text ${fmtAgo(now - stt.end)} in ${fmtDur(stt.dur)}${stt.ok ? "" : `, failed: ${stt.error}`}.` : "No speech recognised in the loaded window.", checked: stt?.end ?? null, affects: "Understanding what you say." },
    { id: "tts", group: "Voice", name: "Speech output", health: tts ? (tts.ok ? "healthy" : "degraded") : "unknown",
      sentence: tts ? `Last spoke ${fmtAgo(now - tts.end)}${tts.ok ? "" : `, failed: ${tts.error}`}.` : "Nothing spoken in the loaded window.", checked: tts?.end ?? null, affects: "Nandi's spoken replies." },
    check("database", "Memory and data", "Memory, reminders and the audit log."),
    check("disk", "Memory and data", "Saving logs, memory and snapshots."),
    check("mcp", "Tools and integrations", "Tools that come from MCP servers."),
    check("config", "Tools and integrations", "Settings every part reads."),
    proc(p => p.owner, "owner", "Background", "Background owner", "Health checks, research, self-improvement and reminders.", "No process owns the background jobs; health checks and reminders aren't running."),
    check("components", "Background", "Nandi's supervised parts."),
    check("latency", "Background", "How quickly replies start."),
    check("turn_errors", "Background", "How many requests fail."),
    { id: "link", group: "This dashboard", name: "Live connection", health: linkHealth, sentence: { live: "Live: changes appear within a second.", connecting: "Connecting…", reconnecting: "Reconnecting…", polling: "Not live: refreshing every 15 s.", "signed-out": "Signed out." }[store.link], checked: null, affects: "How fresh this page is." },
    { id: "telemetry", group: "This dashboard", name: "Telemetry store", health: store.storeState === "ok" ? "healthy" : store.storeState === "missing" ? "unavailable" : "degraded",
      sentence: store.storeState === "ok" ? `Readable, schema version ${store.schema}.` : store.storeState === "missing" ? "data/telemetry.db doesn't exist yet: start Nandi once." : `Can't be read right now (${store.storeState}).`, checked: null, affects: "Everything on this page." },
  ];
  return out;
}

export const HEALTH_WORD: Record<Health, string> = { healthy: "Healthy", degraded: "Degraded", unavailable: "Unavailable", connecting: "Connecting", unknown: "Unknown" };
export const HEALTH_HEX: Record<Health, string> = { healthy: "#2fbf5b", degraded: "#fbb315", unavailable: "#ff5a3d", connecting: "#5aa8ff", unknown: "#7d87a8" };

/** A status mark: shape and word, never colour alone. */
export function healthMark(hl: Health, word = HEALTH_WORD[hl]): string {
  const c = HEALTH_HEX[hl];
  const shape = hl === "healthy" ? `<circle cx="6" cy="6" r="4" fill="${c}"/>`
    : hl === "degraded" ? `<path d="M6 1.5 L10.8 10.2 L1.2 10.2 Z" fill="${c}"/>`
    : hl === "unavailable" ? `<rect x="2.2" y="2.2" width="7.6" height="7.6" rx="1.4" fill="${c}" transform="rotate(45 6 6)"/>`
    : hl === "connecting" ? `<circle cx="6" cy="6" r="4" fill="none" stroke="${c}" stroke-width="1.8" stroke-dasharray="12 7"/>`
    : `<circle cx="6" cy="6" r="4" fill="none" stroke="${c}" stroke-width="1.5" stroke-dasharray="2 2"/>`;
  return `<span class="mark" style="--c:${c}"><svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">${shape}</svg>${esc(word)}</span>`;
}
