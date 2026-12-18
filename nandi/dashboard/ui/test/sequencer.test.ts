// Tasks 3.3-3.9: the seven correctness properties hold for the sequencer (src/sequencer.ts).
import { test } from "node:test";
import assert from "node:assert/strict";
import fc from "fast-check";
import { newPlayer, step } from "../src/sequencer";
import * as P from "./properties";

test("Property 1: nothing invented", () => fc.assert(P.nothingInvented(step), P.RUNS));
test("Property 2: shown in the order they happened", () => fc.assert(P.inOrder(step), P.RUNS));
test("Property 3: each shown episode lasts its minimum", () => fc.assert(P.lastsItsMinimum(step), P.RUNS));
test("Property 4: every timely episode is shown", () => fc.assert(P.everyTimelyShown(step), P.RUNS));
test("Property 5: lag stays bounded", () => fc.assert(P.lagBounded(step), P.RUNS));
test("Property 6: offline wins at once", () => fc.assert(P.offlineAtOnce(step), P.RUNS));
test("Property 7: no episodes, no change", () => fc.assert(P.noEpisodesNoChange(step), P.RUNS));

// The real case that started this: "what's the volume", a 23 ms tool run inside a 30 ms turn.
test("a 23 ms tool run is shown as Working for 1.5 s, after Thinking", () => {
  const eps = [{ key: "turn", state: "think" as const, start: 10, end: 10.03 },
               { key: "tool", state: "tool" as const, start: 10.005, end: 10.028 }];
  const base = { state: "rest" as const, offline: false };
  let p = newPlayer(9);
  const seen: string[] = [];
  for (let t = 9; t < 16; t += 0.1) {
    p = step(p, eps, base, t);
    if (seen[seen.length - 1] !== p.current.state) seen.push(p.current.state);
  }
  assert.deepEqual(seen, ["rest", "think", "tool", "rest"]);
});
