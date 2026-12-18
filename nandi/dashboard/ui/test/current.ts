// Today's behaviour (before the fix), as a stepper: the hologram shows whatever runs at this
// redraw, by presence.ts's priority, else the base. Kept to record the bug the sequencer fixes.
import type { Base, Episode, HoloState, Player } from "../src/sequencer";

const PRIORITY: HoloState[] = ["tool", "speak", "wake", "think", "listen", "error"];

export function currentStep(_p: Player, episodes: readonly Episode[], base: Base, now: number): Player {
  if (base.offline) return { current: { state: "rest", key: null, since: now, offline: true }, shown: new Set() };
  const running = episodes.filter(e => e.start <= now && now < e.end);
  for (const st of PRIORITY) {
    const e = running.find(x => x.state === st);
    if (e) return { current: { state: e.state, key: e.key, since: now, offline: false }, shown: new Set() };
  }
  return { current: { state: base.state, key: null, since: now, offline: false }, shown: new Set() };
}
