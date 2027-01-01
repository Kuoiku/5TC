import assert from "node:assert/strict";
import { chooseTiming, pagePrice, postmortem, pricesMatch, shouldLock } from "../lib/decide.mjs";

assert.equal(pagePrice(49173.65749705389), "$49,173.66");
assert.equal(pagePrice(49188.303121852405), "$49,188.30");
assert.equal(pricesMatch(49176.59060472747, 49176.59060472747), true);
assert.equal(shouldLock(40, 90, true), false);
assert.equal(shouldLock(90, 90, true), true);
assert.equal(shouldLock(180, 90, false), true);

const samples = Array.from({ length: 8 }, () => ({
  outcome: "UP",
  ticks: [
    { elapsed: 30, side: "DOWN", pnl: -0.5 },
    { elapsed: 120, side: "UP", pnl: 0.4 },
  ],
}));
assert.equal(chooseTiming(samples).commitSecond, 120);
assert.equal(chooseTiming(samples.slice(0, 3)).commitSecond, 90);
const abstain = Array.from({ length: 12 }, () => ({
  outcome: "UP",
  ticks: [
    { elapsed: 0, side: "ABSTENERSE", pnl: 0 },
    { elapsed: 90, side: "ABSTENERSE", pnl: 0 },
    { elapsed: 180, side: "ABSTENERSE", pnl: 0 },
  ],
}));
assert.equal(chooseTiming(abstain).commitSecond, 90);
assert.equal(chooseTiming(abstain).samples, 0);
const shadowTicks = Array.from({ length: 8 }, () => ({
  outcome: "UP",
  ticks: [
    { elapsed: 90, side: "ABSTENERSE", shadow: "DOWN", pnl: -0.5 },
    { elapsed: 150, side: "ABSTENERSE", shadow: "UP", pnl: 0.4 },
  ],
}));
assert.equal(chooseTiming(shadowTicks).commitSecond, 150);

const report = postmortem({
  side: "UP",
  outcome: "DOWN",
  pUp: 0.7,
  pMarket: 0.55,
  confidence: 0.7,
  decisionAt: "2026-12-31T00:01:30+00:00",
  elapsed: 90,
  priceToBeat: 100,
  livePrice: 101,
  finalPrice: 99,
  askUp: 0.55,
  askDown: 0.47,
  weights: [0, 0.2, 0, 0],
  feats: [1, 1, 0, 0.5],
  pnl: -0.56,
});
assert.equal(report.verdict, "loss");
assert.ok(report.misleading.includes("fisica-menos-mercado"));
console.log("test_decide: ok");
