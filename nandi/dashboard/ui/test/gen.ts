// Timelines for the hologram's property tests: real-looking episodes (states, starts, lengths,
// some still running), a base state per step, and the moments the page redraws.
import fc from "fast-check";
import { MIN_HOLD, newPlayer, type Base, type Episode, type HoloState, type Player } from "../src/sequencer";

export type Stepper = (p: Player, episodes: readonly Episode[], base: Base, now: number) => Player;
export interface Timeline { episodes: Episode[]; nows: number[]; bases: Base[] }
export interface Shot { now: number; state: HoloState; key: string | null; offline: boolean; base: Base }

export const EPISODE_STATES: HoloState[] = ["wake", "listen", "think", "tool", "speak", "error"];
const state = fc.constantFrom<HoloState>(...EPISODE_STATES);
const anyState = fc.constantFrom<HoloState>("rest", ...EPISODE_STATES);
const length = fc.oneof(fc.double({ min: 0, max: 6, noNaN: true }), fc.constant(Infinity));
const gaps = fc.array(fc.double({ min: 0.05, max: 0.5, noNaN: true }), { minLength: 1, maxLength: 40 });

/** Redraw moments from `from` to `to`, a gap of 0.05-0.5 s each (the gaps repeat). */
function moments(g: number[], from: number, to: number): number[] {
  const out: number[] = [];
  for (let t = from, i = 0; t <= to; t += g[i++ % g.length]) out.push(t);
  return out;
}

export const episodes = fc.array(fc.record({ state, start: fc.double({ min: 0, max: 30, noNaN: true }), dur: length }), { maxLength: 12 })
  .map(list => list.map((e, i): Episode => ({ key: `e${i}`, state: e.state, start: e.start, end: e.start + e.dur })));

/** Any timeline; `offline` decides whether Nandi may stop running at some steps. */
export function timeline(opts: { offline?: boolean; empty?: boolean } = {}): fc.Arbitrary<Timeline> {
  return fc.record({ eps: opts.empty ? fc.constant<Episode[]>([]) : episodes, g: gaps, baseState: anyState,
    offlineAt: fc.array(fc.boolean(), { minLength: 1, maxLength: 30 }), baseAt: fc.array(anyState, { minLength: 1, maxLength: 30 }) })
    .map(({ eps, g, baseState, offlineAt, baseAt }) => {
      const nows = moments(g, -1, 45);
      const bases = nows.map((_, i): Base => ({
        state: opts.empty ? baseAt[i % baseAt.length] : baseState,
        offline: !!opts.offline && offlineAt[Math.floor(i / 7) % offlineAt.length],
      }));
      return { episodes: eps, nows, bases };
    });
}

/** Episodes spaced so none waits behind another for long: each starts once the one before has
 * had its minimum hold, plus a redraw gap. */
export const spaced: fc.Arbitrary<Timeline> = fc.record({
  list: fc.array(fc.record({ state, gap: fc.double({ min: 0, max: 3, noNaN: true }), dur: length }), { maxLength: 10 }),
  g: gaps,
}).map(({ list, g }) => {
  let t = 0;
  const eps: Episode[] = list.map((e, i) => {
    const ep = { key: `e${i}`, state: e.state, start: t, end: t + e.dur };
    t += MIN_HOLD[e.state] + 0.5 + e.gap;
    return ep;
  });
  const nows = moments(g, -1, t + 10);
  return { episodes: eps, nows, bases: nows.map((): Base => ({ state: "rest", offline: false })) };
});

/** What the hologram shows at each redraw. */
export function play(stepper: Stepper, tl: Timeline): Shot[] {
  let p = newPlayer(tl.nows[0] ?? 0);
  return tl.nows.map((now, i) => {
    p = stepper(p, tl.episodes, tl.bases[i], now);
    return { now, state: p.current.state, key: p.current.key, offline: p.current.offline, base: tl.bases[i] };
  });
}
