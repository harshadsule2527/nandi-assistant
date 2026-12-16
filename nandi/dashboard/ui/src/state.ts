// View state shared by every view. `t` is the moment being looked at: in live mode it follows
// the clock; moving the scrubber, clicking the Line or pressing an arrow key looks back to an
// earlier moment, and End (or "Back to live") returns.

import { store } from "./store";

export const state = {
  t: 0,
  live: true,
  zoom: 300 as number,                  // seconds shown by the Line; 0 = the whole window
  range: null as [number, number] | null,  // a dragged zoom
  solo: null as string | null,          // a lane shown alone
  hl: null as string | null,            // the trace lit across panels
  hover: null as number | null,
  brush: null as [number, number] | null,
  view: "now",
  first: true,
  seen: new Set<string>(),
};

/** The window's bounds: its start and now. */
export const bounds = (): [number, number] => [store.lo, store.now()];

export function syncClock(): void {
  const [lo, hi] = bounds();
  if (state.live) state.t = hi;
  else state.t = Math.min(hi, Math.max(lo, state.t));
}

/** The span of time the Line shows. */
export function viewRange(): [number, number] {
  const [LO, HI] = bounds();
  if (state.range) return state.range;
  if (!state.zoom || state.zoom >= HI - LO) return [LO, HI];
  const hi = Math.min(HI, Math.max(LO + state.zoom, state.t + state.zoom * 0.2));
  return [Math.max(LO, hi - state.zoom), hi];
}
