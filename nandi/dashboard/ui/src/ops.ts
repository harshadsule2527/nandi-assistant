// Operations in plain words: each request as the steps it really took (from its spans), and
// the background work and events around it. Shared by the home page and Activity.

import { store } from "./store";
import { model, said, checkName } from "./model";
import { esc, quote, fmtDur, errWords } from "./util";

export type OpStatus = "running" | "done" | "failed" | "warn";
export interface Step { at: number; text: string; status: OpStatus; dur?: number | null }
export interface Op { key: string; ts: number; end: number; title: string; kind: string; status: OpStatus; dur: number | null; href?: string; trace?: string; steps?: Step[] }

const ROUTES: Record<string, string> = {
  agent: "a task that may need tools", chat: "a conversation", fast: "a quick command", web: "a web lookup",
  "open website": "opening a website", memory: "something to remember", reminder: "a reminder",
};

/** The steps one request took, in order, as of time `t`. */
export function turnSteps(trace: string, t: number): Step[] {
  const m = model();
  const turn = m.turns.find(x => x.trace === trace);
  if (!turn) return [];
  const out: Step[] = [];
  const req = m.requestOf(turn);
  const words = said(turn);
  out.push({ at: req ? req.start : turn.start, status: "done",
    text: words.startsWith("“") ? `You ${req ? "said" : "typed"} ${esc(words)}` : esc(words) });
  const intent = turn.attrs["nandi.intent"];
  if (intent) out.push({ at: turn.start, text: `Understood it as ${esc(ROUTES[intent] || `the ${intent} route`)}`, status: "done" });
  for (const s of m.kidsOf(trace).filter(s => s.start <= t)) {
    const running = s.end > t;
    const st: OpStatus = running ? "running" : s.ok && s.attrs["nandi.tool.ok"] !== false ? "done" : "failed";
    const dur = running ? (t - s.start) * 1000 : s.dur;
    if (s.name === "nandi.memory.recall") out.push({ at: s.start, text: `Recalled ${esc(s.attrs["nandi.memory.hits"] ?? 0)} fact${s.attrs["nandi.memory.hits"] === 1 ? "" : "s"} from memory`, status: st, dur });
    else if (s.name === "nandi.model") {
      const fc = s.attrs["nandi.first_chunk_ms"];
      const toks = s.attrs["nandi.tokens.out"];
      out.push({ at: s.start, status: st, dur, text: running ? `Asking ${esc(s.attrs["nandi.model"])}` + (fc == null ? ", waiting for its first word" : ", writing")
        : st === "failed" ? `${esc(s.attrs["nandi.model"])} failed: ${esc(s.error || "no answer")}`
        : `${esc(s.attrs["nandi.model"])} answered${fc != null ? `, first word after ${fmtDur(fc)}` : ""}${toks != null ? `, ${esc(toks)} tokens` : ""}` });
    } else if (s.name === "nandi.tool") {
      out.push({ at: s.start, status: st, dur, text: running ? `Using <b>${esc(s.attrs["nandi.tool"])}</b>` : st === "failed" ? `<b>${esc(s.attrs["nandi.tool"])}</b> failed${s.error ? `: ${esc(s.error)}` : ""}` : `Used <b>${esc(s.attrs["nandi.tool"])}</b>` });
    }
  }
  const reply = m.replyOf(turn);
  if (reply && reply.start <= t) out.push({ at: reply.start, status: reply.end > t ? "running" : "done", dur: reply.end > t ? (t - reply.start) * 1000 : reply.dur, text: `${reply.end > t ? "Saying" : "Said"} ${esc(quote(String(reply.attrs.text || "").slice(0, 160)))}` });
  if (turn.end <= t) {
    if (!turn.ok) out.push({ at: turn.end, status: "failed", text: `Ended without a reply: ${esc(errWords(turn.error))}` });
    else if (!reply) out.push({ at: turn.end, status: "done", text: "Finished (answered in text, not aloud)" });
  }
  return out.sort((a, b) => a.at - b.at);
}

export function operationsAt(t: number): Op[] {
  const m = model(), ops: Op[] = [];
  for (const tr of m.turns.filter(x => x.start <= t)) {
    const done = tr.end <= t;
    const tool = m.kidsOf(tr.trace).find(s => s.name === "nandi.tool" && s.start <= t);
    ops.push({ key: tr.id, ts: tr.start, end: tr.end, trace: tr.trace, kind: tool ? tool.attrs["nandi.tool"] : "request",
      title: esc(said(tr)), status: !done ? "running" : tr.ok ? "done" : "failed", dur: done ? tr.dur : (t - tr.start) * 1000, href: `#/trace/${tr.trace}` });
  }
  const bgNames: Record<string, (s: any, done: boolean) => string> = {
    "nandi.health": (s, done) => !done ? "Running the health checks" : s.attrs["nandi.health.not_ok"] ? `Health checks: ${esc(String(s.attrs["nandi.health.not_ok"]).split(",").map(checkName).join(", "))} not passing` : "Health checks: all passing",
    "nandi.research": (s, done) => done ? `Research: ${esc(s.attrs["nandi.research.packages"] ?? 0)} packages and ${esc(s.attrs["nandi.research.feeds"] ?? 0)} feeds checked, ${esc(s.attrs["nandi.research.found"] ?? 0)} findings` : "Research: checking packages and feeds",
    "nandi.diagnosis": s => `Diagnosis written: ${esc(s.attrs["nandi.trigger"] || "")}`,
    "nandi.improve.cycle": () => "Self-improvement looked for mistakes",
    "nandi.snapshot.create": () => "Saved a known-good snapshot of config and data",
  };
  for (const s of m.spans.filter(s => bgNames[s.name] && s.start <= t && !s.parent)) {
    const done = s.end <= t;
    const bad = s.name === "nandi.health" && s.attrs["nandi.health.not_ok"];
    ops.push({ key: s.id, ts: s.start, end: s.end, trace: s.trace, kind: "background", title: bgNames[s.name](s, done),
      status: !done ? "running" : !s.ok ? "failed" : bad ? "warn" : "done", dur: done ? s.dur : (t - s.start) * 1000, href: `#/trace/${s.trace}` });
  }
  for (const s of m.spans.filter(s => s.name === "tts" && !s.reply_to && !s.wake_ack && s.start <= t))
    ops.push({ key: s.id, ts: s.start, end: s.end, trace: s.trace, kind: "announcement", title: `Said aloud: ${esc(quote(String(s.attrs.text || "").slice(0, 100)))}`, status: s.end > t ? "running" : "done", dur: s.dur });
  const EV: Record<string, (e: any) => string> = {
    "model.fallback": e => `${esc(e.name)} stopped answering; using the fallback model`,
    "model.back": e => `${esc(e.name)} is answering again`,
    "model.heavy_fallback": e => `The heavy model ${esc(e.name)} wasn't available; used the chat model`,
    "mic.lost": () => "Lost the microphone", "mic.reopened": () => "Reopened the microphone",
    "mic.muted": e => `Muted the microphone${e.details?.by ? ` (from the ${esc(e.details.by)})` : ""}`,
    "mic.unmuted": e => `Turned the microphone back on${e.details?.by ? ` (from the ${esc(e.details.by)})` : ""}`,
    "process.start": e => `${esc(e.service)} started`, "process.stop": e => `${esc(e.service)} stopped`,
  };
  for (const e of store.events.filter(e => e.ts <= t))
    ops.push({ key: `e${e.id}`, ts: e.ts, end: e.ts, kind: "event", title: EV[e.kind]?.(e) ?? esc(e.summary || `${e.kind} ${e.name}`),
      status: e.status === "error" ? "failed" : e.status === "warning" ? "warn" : "done", dur: null, href: e.trace ? `#/trace/${e.trace}` : undefined });
  return ops.sort((a, b) => b.ts - a.ts);
}

export const OP_MARK: Record<OpStatus, string> = {
  running: '<svg class="opm spin" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><circle cx="6" cy="6" r="4.2" fill="none" stroke="#5AA8FF" stroke-width="1.8" stroke-dasharray="14 8"/></svg>',
  done: '<svg class="opm" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.2 6.3 L4.8 8.8 L9.8 3.4" fill="none" stroke="#2fbf5b" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  failed: '<svg class="opm" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M3 3 L9 9 M9 3 L3 9" stroke="#ff5a3d" stroke-width="2.2" stroke-linecap="round"/></svg>',
  warn: '<svg class="opm" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.5 L10.8 10.2 L1.2 10.2 Z" fill="#fbb315"/></svg>',
};
export const OP_WORD: Record<OpStatus, string> = { running: "Running", done: "Done", failed: "Failed", warn: "Warning" };

/** A request's steps as a vertical list (HTML). */
export function stepsHtml(steps: Step[]): string {
  return `<ol class="steps-v">${steps.map(s => `<li data-st="${s.status}">${OP_MARK[s.status]}<span class="txt">${s.text}</span>${s.dur != null ? `<span class="d">${fmtDur(s.dur)}</span>` : ""}</li>`).join("")}</ol>`;
}
