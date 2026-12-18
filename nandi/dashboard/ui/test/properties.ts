// The seven correctness properties of the design (.kiro/specs/hologram-live-states/design.md),
// written once for any stepper: the new sequencer, and today's behaviour (current.ts).
import fc from "fast-check";
import { MAX_LAG, MIN_HOLD, type Episode } from "../src/sequencer";
import { play, spaced, timeline, type Stepper } from "./gen";

const MAX_GAP = 0.5;   // the longest gap between redraws in the generated timelines
const MAX_HOLD = Math.max(...Object.values(MIN_HOLD));
const find = (eps: Episode[], key: string | null) => eps.find(e => e.key === key);

/** Property 1: what is shown is the base state, or an episode that has started. */
export const nothingInvented = (s: Stepper) => fc.property(timeline({ offline: true }), tl =>
  play(s, tl).every(shot => {
    if (shot.offline) return shot.base.offline;
    if (shot.key === null) return shot.state === shot.base.state;
    const e = find(tl.episodes, shot.key);
    return !!e && e.start <= shot.now && e.state === shot.state;
  }));

/** Property 2: episodes are shown in the order they started. */
export const inOrder = (s: Stepper) => fc.property(timeline(), tl => {
  const keys: string[] = [];
  for (const shot of play(s, tl)) if (shot.key !== null && keys[keys.length - 1] !== shot.key) keys.push(shot.key);
  const eps = keys.map(k => find(tl.episodes, k)!);
  return eps.every((e, i) => i === 0 || eps[i - 1].start < e.start || (eps[i - 1].start === e.start && eps[i - 1].key < e.key));
});

/** Property 3: once shown, an episode stays for at least its minimum hold. */
export const lastsItsMinimum = (s: Stepper) => fc.property(timeline(), tl => {
  const shots = play(s, tl);
  for (let i = 0; i < shots.length; i++) {
    const k = shots[i].key;
    if (k === null || (i > 0 && shots[i - 1].key === k)) continue;
    let j = i;
    while (j < shots.length && shots[j].key === k) j++;
    if (j < shots.length && shots[j].now - shots[i].now < MIN_HOLD[shots[i].state] - 1e-9) return false;
  }
  return true;
});

/** Property 4: when episodes don't pile up, every one of them is shown. */
export const everyTimelyShown = (s: Stepper) => fc.property(spaced, tl => {
  const seen = new Set(play(s, tl).map(shot => shot.key));
  return tl.episodes.every(e => seen.has(e.key));
});

/** Property 5: the hologram is never far behind: a shown episode runs, or ended recently. */
export const lagBounded = (s: Stepper) => fc.property(timeline(), tl =>
  play(s, tl).every(shot => {
    const e = find(tl.episodes, shot.key);
    return !e || e.end > shot.now || shot.now - e.end <= MAX_LAG + MAX_HOLD + MAX_GAP + 1e-9;
  }));

/** Property 6: when Nandi isn't running, the hologram says so at once. */
export const offlineAtOnce = (s: Stepper) => fc.property(timeline({ offline: true }), tl =>
  play(s, tl).every(shot => !shot.base.offline || shot.offline));

/** Property 7: with nothing happening, the hologram shows the base state. */
export const noEpisodesNoChange = (s: Stepper) => fc.property(timeline({ empty: true, offline: true }), tl =>
  play(s, tl).every(shot => shot.offline === shot.base.offline && (shot.offline || (shot.key === null && shot.state === shot.base.state))));

export const RUNS = { numRuns: 200 };
