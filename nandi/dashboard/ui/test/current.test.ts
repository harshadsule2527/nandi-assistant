// Tasks 1.2 and 2: today's behaviour, before the fix.
//   1.2  Properties 3 and 4 FAIL on it: that is the bug. fast-check finds a counterexample at
//        once, typically a single short tool run (start 0, length 0) that is never shown, or
//        shown for one redraw. These tests assert that a counterexample exists, as a record.
//   2.x  Properties 6 and 7 PASS on it: the behaviour the fix must keep.
import { test } from "node:test";
import assert from "node:assert/strict";
import fc from "fast-check";
import { currentStep } from "./current";
import { play } from "./gen";
import { everyTimelyShown, lastsItsMinimum, noEpisodesNoChange, offlineAtOnce, RUNS } from "./properties";

// A fixed seed: a record of the bug must not depend on whether a random run finds it.
const SEEDED = { numRuns: 1000, seed: 20261216 };

test("bug: the real case, a 23 ms tool run, is never shown today", () => {
  const eps = [{ key: "turn", state: "think" as const, start: 10, end: 10.03 },
               { key: "tool", state: "tool" as const, start: 10.005, end: 10.028 }];
  const shots = play(currentStep, { episodes: eps, nows: Array.from({ length: 60 }, (_, i) => 9 + i * 0.1),
    bases: Array.from({ length: 60 }, () => ({ state: "rest" as const, offline: false })) });
  assert.ok(!shots.some(s => s.state === "tool"), "today the tool run falls between two redraws");
});

test("bug: today a short state isn't held for its minimum (Property 3 fails)", () => {
  const r = fc.check(lastsItsMinimum(currentStep), SEEDED);
  assert.ok(r.failed, "expected today's behaviour to cut a state short");
  console.log("  counterexample:", JSON.stringify(r.counterexample?.[0]?.episodes));
});

test("bug: today a short state can be skipped entirely (Property 4 fails)", () => {
  const r = fc.check(everyTimelyShown(currentStep), SEEDED);
  assert.ok(r.failed, "expected today's behaviour to skip a state");
  console.log("  counterexample:", JSON.stringify(r.counterexample?.[0]?.episodes));
});

test("kept: offline shows at once (Property 6 holds today)", () => {
  fc.assert(offlineAtOnce(currentStep), RUNS);
});

test("kept: with nothing happening the base state shows (Property 7 holds today)", () => {
  fc.assert(noEpisodesNoChange(currentStep), RUNS);
});
