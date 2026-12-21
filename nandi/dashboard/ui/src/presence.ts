// The presence column: the hologram, what Nandi is doing in one sentence, the command box and
// the microphone. It is one persistent element: centre stage on the home page, docked on the
// left everywhere else, so Nandi is always in view and the hologram never restarts.

import { store } from "./store";
import { Hologram } from "./holo";
import { presenceAt, micAt, issuesAt, STATE_COLOUR, type ServiceProbe, type Presence } from "./live";
import { model, said } from "./model";
import { episodesFrom } from "./episodes";
import { newPlayer, step, type Episode, type Player } from "./sequencer";
import { $, esc, fmtDur, fmtT, fmtHM, api, quote, SignedOut } from "./util";
import { voice, type VoiceState } from "./voice";
import { Rings } from "./rings";

let holo: Hologram | null = null;
let probe: ServiceProbe | null = null;
export const getProbe = (): ServiceProbe | null => probe;

const MOTION_KEY = "nandi.dashboard.motion";
const reduced = matchMedia("(prefers-reduced-motion: reduce)");

interface Exchange { at: number; you: string; reply?: string; error?: string; ms?: number }
const exchanges: Exchange[] = [];
/** What was last typed here and Nandi's answer, for the home page's subtitles. */
export const lastExchange = (): Exchange | undefined => exchanges[0];
let rings: Rings | null = null;

export function mountPresence(onProbe: () => void): void {
  const canvas = $<HTMLCanvasElement>("#holo")!, stage = $("#stage")!;
  try {
    holo = new Hologram(canvas, stage);
  } catch (err) {
    // No WebGL2 and no 2D canvas: say so where the hologram would be.
    stage.innerHTML = `<p class="holo-missing">The hologram can't be drawn in this browser (${esc((err as Error).message)}).</p>`;
  }
  rings = new Rings($<HTMLCanvasElement>("#rings")!, $("#dial")!);
  applyMotion();
  reduced.addEventListener("change", applyMotion);
  $("#motion")!.addEventListener("click", () => {
    localStorage.setItem(MOTION_KEY, motionOn() ? "still" : "animate");
    applyMotion();
  });
  $<HTMLFormElement>("#ask-nandi")!.addEventListener("submit", e => { e.preventDefault(); send(); });
  $<HTMLInputElement>("#ask-input-nandi")!.addEventListener("input", () => {
    const input = $<HTMLInputElement>("#ask-input-nandi")!, btn = $<HTMLButtonElement>("#ask-send")!;
    btn.disabled = !probe?.reachable || btn.dataset.busy === "1" || !input.value.trim();
  });
  $("#mic-toggle")!.addEventListener("click", toggleMute);
  // Levels arrive about ten times a second: they go straight to the hologram and the meter.
  // Only a change of mute, availability or a pending request redraws the rest.
  let shown = "";
  voice.onChange(v => {
    holo?.setLevels(v.available ? (v.mic ?? 0) : null, v.available ? (v.speaker ?? 0) : null);
    const meter = $("#mic-meter")!;
    const pct = Math.round((v.mic ?? 0) * 100);
    meter.style.setProperty("--lv", String(v.mic ?? 0));
    meter.setAttribute("aria-valuenow", String(pct));
    const key = `${v.available}|${v.muted}|${voice.pending}|${voice.error}`;
    if (key !== shown) { shown = key; onProbe(); }
  });
  voice.start();
  const poll = () => api<{ service: ServiceProbe | null }>("/api/system")
    .then(r => { probe = r.service; onProbe(); }).catch(() => {});
  poll();
  setInterval(poll, 15000);
}

/** The hologram moves unless the owner pressed "Hold still" here. It doesn't follow the system's
 * reduced-motion setting: Windows sets that whenever its animation effects are off (they were on
 * the owner's PC, 2026-12-16), which froze every state, and the moving hologram is the page's
 * purpose. The rest of the page's motion still follows the setting. */
function motionOn(): boolean {
  try {
    const pick = localStorage.getItem(MOTION_KEY);
    return pick ? pick === "animate" : true;
  } catch {
    return true;
  }
}
function applyMotion(): void {
  const on = motionOn();
  holo?.setAnimate(on);
  if (rings) rings.smooth = on;   // held still: the rings step once a second instead of sweeping
  const b = $("#motion")!;
  b.setAttribute("aria-pressed", String(on));
  b.textContent = on ? "Hold still" : "Animate";
  b.title = on ? `Stop the hologram's motion (state changes still show)${reduced.matches
    ? ". Your system asks for less motion; the hologram moves anyway, as it shows what Nandi is doing" : ""}` : "Animate the hologram";
}

// ---------------------------------------------------------------- which state to show

let player: Player = newPlayer();
let followUp: number | undefined;

/** What an episode the sequencer chose says in words, from its own span. */
function describe(ep: Episode, now: number): Presence {
  const colour = STATE_COLOUR[ep.state];
  const base = { holo: ep.state, offline: false, since: ep.start, colour };
  if (ep.state === "wake") return { ...base, word: "Heard its name", line: "Answering to its name. Say what you need.", trace: null };
  // Inside the episode, presenceAt says it best (which model, how long it has waited), but only
  // when it describes this episode's own request: two steps can overlap, and its words for
  // another request's tool were shown under this one (2026-12-16).
  const trace = ep.key.split("/")[0];
  if (ep.end > ep.start) {
    const t = Math.min(ep.end - 1e-3, Math.max(ep.start + 1e-3, now));
    const p = presenceAt(t, true);
    if (p.holo === ep.state && p.trace === trace) return { ...p, since: ep.start };
  }
  const m = model();
  const s = m.spans.find(x => ep.key.startsWith(`${x.trace}/${x.id}`));
  const turn = s ? m.turns.find(x => x.trace === (m.turnOf(s) ?? s.trace)) : undefined;
  const about = turn ? ` for ${esc(said(turn))}` : "";
  switch (ep.state) {
    case "tool": return { ...base, word: "Working", line: `Ran <b>${esc(s?.attrs["nandi.tool"] ?? "a tool")}</b>${about}.`, trace: s?.trace ?? null };
    case "think": return { ...base, word: "Thinking", line: turn ? `About ${esc(said(turn))}.` : "Working out what to do.", trace: turn?.trace ?? null };
    case "speak": return { ...base, word: "Speaking", line: s?.attrs.text ? `Saying ${esc(quote(String(s.attrs.text).slice(0, 140)))}` : "Saying the answer.", trace: s?.trace ?? null };
    case "listen": return { ...base, word: "Listening", line: "Hearing you and turning your words into text.", trace: s?.trace ?? null };
    case "error": return { ...base, word: "A request failed", line: turn ? `${esc(said(turn))} ended without a reply. <a href="#/case/${esc(turn.trace)}">See what happened</a>.` : "A request ended without a reply.", trace: turn?.trace ?? null };
    default: return { ...base, word: "Resting", line: "", trace: null };
  }
}

/** The state to show now: what live.ts says is true, with short real states held long enough
 * to be seen (sequencer.ts). */
function shownPresence(now: number): Presence {
  const truth = presenceAt(now, true);
  const eps = episodesFrom(model().spans, store.events, now);
  player = step(player, eps, { state: truth.holo, offline: truth.offline }, now);
  // While something is held or waiting, redraw soon, so a 1.5 s hold ends on time without new data.
  const busy = player.current.key !== null || eps.some(e => !player.shown.has(e.key) && e.start <= now);
  if (busy && followUp === undefined) followUp = window.setTimeout(() => { followUp = undefined; renderPresence(); }, 120);
  const ep = player.current.key !== null ? eps.find(e => e.key === player.current.key) : undefined;
  return ep && !truth.offline ? describe(ep, now) : truth;
}

/** Update the column from the live state (called on every render tick). */
export function renderPresence(): void {
  const now = store.now();
  const p = shownPresence(now);
  holo?.setState(p.holo);
  holo?.setPresence(!p.offline);
  // Home draws the head larger in its stage (2026-12-16, the owner: "a little bigger"); docked keeps it.
  // Measured: with the stage at 71% of the dial, 1.18 makes the head ~23% larger than before at
  // 1440×900 and 1280×800, still inside the inner ring, with nothing scrolling.
  holo?.setZoom($("#shell")?.dataset.layout === "centre" ? 1.18 : 1);
  const col = $("#presence")!;
  col.style.setProperty("--state", p.colour);
  col.dataset.state = p.offline ? "offline" : p.holo;
  const word = $("#state-word")!;
  if (word.textContent !== p.word) word.textContent = p.word;
  const line = $("#state-line")!;
  if (line.innerHTML !== p.line) line.innerHTML = p.line;
  $("#state-since")!.textContent = p.since && !p.offline ? (p.word === "Resting" ? "" : p.word === "Muted" ? `since ${fmtHM(p.since)}` : `for ${fmtDur((now - p.since) * 1000)}`) : "";
  const open = $<HTMLAnchorElement>("#state-open")!;
  open.hidden = !p.trace;
  if (p.trace) open.href = `#/trace/${p.trace}`;

  const mic = micAt(now);
  const micEl = $("#mic")!;
  micEl.dataset.mic = mic.state;
  // Offline, the caption already says how to start everything: keep this line short.
  $("#mic-text")!.textContent = p.offline && mic.state === "off" ? "Microphone off: voice isn't running." : mic.text;
  renderMute(voice.state);

  const ready = !!probe?.reachable;
  const input = $<HTMLInputElement>("#ask-input-nandi")!, btn = $<HTMLButtonElement>("#ask-send")!;
  const busy = btn.dataset.busy === "1";
  input.disabled = !ready && !busy;
  btn.disabled = !ready || busy || !input.value.trim();
  input.placeholder = !probe ? "Checking…" : ready ? "Type to Nandi, then press Enter" : "Type to Nandi";
  $("#ask-note")!.innerHTML = !probe || ready ? "" : p.offline ? `Typing works once Nandi's service runs (<code>python -m nandi start</code> starts it).` : `Nandi's service isn't answering at ${esc(probe.url)}. Start it with <code>python -m nandi serve</code> to type here.`;

  const crit = issuesAt(now).filter(i => i.severity === "critical").length;
  document.title = `${crit ? `(${crit}) ` : ""}Nandi: ${p.word}`;
}

async function send(): Promise<void> {
  const input = $<HTMLInputElement>("#ask-input-nandi")!, btn = $<HTMLButtonElement>("#ask-send")!;
  const message = input.value.trim();
  if (!message || btn.dataset.busy === "1") return;
  const ex: Exchange = { at: store.now(), you: message };
  exchanges.unshift(ex);
  exchanges.splice(4);
  input.value = "";
  btn.dataset.busy = "1";
  btn.textContent = "Sending…";
  renderExchanges();
  const began = performance.now();
  try {
    const r = await fetch("/api/chat", {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Nandi-Dashboard": "1" },
      body: JSON.stringify({ message }),
    });
    if (r.status === 401) throw new SignedOut();
    const body = await r.json().catch(() => ({}));
    if (r.ok) ex.reply = String(body.reply ?? "");
    else ex.error = String(body.error || body.detail || `the dashboard answered ${r.status}`);
  } catch (err) {
    ex.error = (err as Error).message || "couldn't reach the dashboard server";
  } finally {
    ex.ms = performance.now() - began;
    btn.dataset.busy = "0";
    btn.textContent = "Send";
    renderExchanges();
    renderPresence();
    input.focus();
  }
}

function renderExchanges(): void {
  const box = $("#exchanges")!;
  box.hidden = !exchanges.length;
  box.innerHTML = exchanges.map(e => `<li>
    <p class="you"><span class="who">You, ${fmtT(e.at)}</span>${esc(e.you)}</p>
    ${e.reply != null ? `<p class="nandi"><span class="who">Nandi, after ${fmtDur(e.ms)}</span>${esc(e.reply) || "<em>(no words in the reply)</em>"}</p>`
      : e.error ? `<p class="nandi failed"><span class="who">Not sent</span>${esc(e.error)}</p>`
      : `<p class="nandi waiting"><span class="who">Nandi</span>Working on it…</p>`}</li>`).join("");
}

export { STATE_COLOUR };

// ---------------------------------------------------------------- the microphone mute

/** The mute button and level meter show only what voice reports; a click waits for voice to confirm. */
function renderMute(v: VoiceState): void {
  const btn = $<HTMLButtonElement>("#mic-toggle")!, meter = $("#mic-meter")!, err = $("#mic-error")!;
  const can = v.available && micAt(store.now()).state !== "lost";
  btn.hidden = !can && voice.pending == null;
  meter.hidden = !v.available || !!v.muted;
  const muted = !!v.muted;
  btn.disabled = voice.pending != null;
  btn.setAttribute("aria-pressed", String(muted));
  btn.textContent = voice.pending != null ? (voice.pending ? "Muting…" : "Unmuting…") : muted ? "Unmute" : "Mute";
  btn.title = muted ? "Let Nandi hear the microphone again" : "Stop Nandi hearing anything until you unmute (stays muted if voice restarts). Shortcut: M";
  err.hidden = !voice.error;
  err.textContent = voice.error ? `Couldn't change the microphone: ${voice.error}` : "";
}

export function toggleMute(): void {
  if (!voice.state.available || voice.pending != null) return;
  void voice.setMuted(!voice.state.muted);
}
