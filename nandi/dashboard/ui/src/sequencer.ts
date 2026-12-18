// Which state the hologram shows, and for how long (.kiro/specs/hologram-live-states).
//
// Nandi's states are often shorter than the hologram needs to show them: most tool runs take
// about 40 ms, "Yes?" after its name about 0.4 s, a memory recall 7 ms. Shown only while they
// run, they flash past or never appear. The sequencer keeps the episodes that really happened
// and plays them in the order they started, each for at least its minimum time (MIN_HOLD), so
// every state is seen. It never shows a state that didn't happen: what it shows is an episode
// that started, or the base state (what live.ts says is true now). It never falls far behind
// (episodes that ended more than MAX_LAG ago are skipped), and "not running" shows at once.
//
// Pure: no DOM and no imports, so it is property-tested under Node (test/sequencer.test.ts).

export type HoloState = "rest" | "wake" | "listen" | "think" | "tool" | "speak" | "error";

/** One real occurrence of a state, from a span, an event or a failed turn. */
export interface Episode {
  key: string;
  state: HoloState;
  start: number;      // seconds (unix)
  end: number;        // Infinity while it runs
}

/** What is true now when no episode is due (live.ts presenceAt): its state and whether Nandi runs. */
export interface Base {
  state: HoloState;
  offline: boolean;
}

export interface Showing {
  state: HoloState;
  key: string | null;        // the episode shown, or null for the base
  since: number;             // when it started being shown
  offline: boolean;
}

export interface Player {
  current: Showing;
  shown: Set<string>;        // episodes already played (or skipped as too old)
}

/** Seconds a state stays once shown, long enough for its motion to be seen. */
export const MIN_HOLD: Record<HoloState, number> = {
  wake: 1.8, tool: 1.5, think: 1.5, error: 3, listen: 0.8, speak: 0.8, rest: 0,
};
/** Episodes that ended longer ago than this are skipped, never played late. */
export const MAX_LAG = 3;

export function newPlayer(now = 0): Player {
  return { current: { state: "rest", key: null, since: now, offline: false }, shown: new Set() };
}

const byStart = (a: Episode, b: Episode) => a.start - b.start || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0);

/** The next state to show at `now`. Returns a new player; the given one is not changed. */
export function step(p: Player, episodes: readonly Episode[], base: Base, now: number): Player {
  const present = new Set(episodes.map(e => e.key));
  // Forget episodes that have left the look-back window, so `shown` stays small.
  const shown = new Set([...p.shown].filter(k => present.has(k)));
  const cur = p.current;
  const show = (state: HoloState, key: string | null): Player => ({
    current: state === cur.state && key === cur.key && !cur.offline ? cur : { state, key, since: now, offline: false },
    shown,
  });

  // 1. Not running: say so at once, whatever is queued.
  if (base.offline) {
    for (const e of episodes) if (e.start <= now) shown.add(e.key);
    return { current: cur.offline ? cur : { state: "rest", key: null, since: now, offline: true }, shown };
  }
  // 2. The episode on show hasn't had its minimum yet: keep it.
  if (cur.key !== null && !cur.offline && now - cur.since < MIN_HOLD[cur.state]) return { current: cur, shown };
  // 3. The earliest episode not yet played that has started and isn't too old.
  for (const e of [...episodes].sort(byStart)) {
    if (shown.has(e.key) || e.start > now) continue;
    shown.add(e.key);
    if (e.end < now - MAX_LAG) continue;          // too old: skipped
    return { current: { state: e.state, key: e.key, since: now, offline: false }, shown };
  }
  // 4. The episode on show is still running: keep it.
  const running = cur.key !== null && episodes.some(e => e.key === cur.key && e.end > now);
  if (running && !cur.offline) return { current: cur, shown };
  // 5. Otherwise what is true now.
  return show(base.state, null);
}
