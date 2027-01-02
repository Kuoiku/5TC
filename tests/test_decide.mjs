import assert from "node:assert/strict";
import { chooseTiming, commitSecond, pagePrice, postmortem, pricesMatch, publicModelDecision, shouldLock } from "../lib/decide.mjs";

assert.equal(pagePrice(49173.65749705389), "$49,173.66");
assert.equal(pagePrice(49188.303121852405), "$49,188.30");
assert.equal(pricesMatch(49176.59060472747, 49176.59060472747), true);
assert.equal(shouldLock(40, 180, true), false);
assert.equal(shouldLock(179, 180, true), false);
assert.equal(shouldLock(180, 180, true), true);
assert.equal(shouldLock(180, 180, false), true);
assert.equal(shouldLock(299, 180, false), true);
assert.deepEqual(publicModelDecision(0.62, 0.55, 0.51, 101, 100), { side: "UP", confidence: 0.51 });
assert.equal(publicModelDecision(0.41, 0.55, 0.40, 99, 100).side, "DOWN");
assert.deepEqual(publicModelDecision(0.5012795903410082, 0.002, 0.011, 47164.31, 47207.73), { side: "DOWN", confidence: 0.989 });
assert.deepEqual(publicModelDecision(0.4987204096589918, 0.998, 0.989, 47207.73, 47164.31), { side: "UP", confidence: 0.989 });
assert.equal(publicModelDecision(null, null, null, 101, 100).side, "UP");
assert.equal(publicModelDecision(null, null, null, null, null).side, null);
assert.equal(shouldLock(300, 180, true), false);
assert.equal(commitSecond(60), 180);

const samples = Array.from({ length: 8 }, () => ({
  outcome: "UP",
  ticks: [
    { elapsed: 180, side: "DOWN", pnl: -0.5 },
    { elapsed: 210, side: "UP", pnl: 0.4 },
  ],
}));
assert.equal(chooseTiming(samples).commitSecond, 210);
assert.equal(chooseTiming(samples.slice(0, 3)).commitSecond, 180);
const abstain = Array.from({ length: 12 }, () => ({
  outcome: "UP",
  ticks: [
    { elapsed: 180, side: "WAIT", pnl: 0 },
    { elapsed: 210, side: "WAIT", pnl: 0 },
  ],
}));
assert.equal(chooseTiming(abstain).commitSecond, 180);
assert.equal(chooseTiming(abstain).samples, 0);
const shadowTicks = Array.from({ length: 8 }, () => ({
  outcome: "UP",
  ticks: [
    { elapsed: 180, side: "WAIT", shadow: "DOWN", pnl: -0.5 },
    { elapsed: 210, side: "WAIT", shadow: "UP", pnl: 0.4 },
  ],
}));
assert.equal(chooseTiming(shadowTicks).commitSecond, 210);

const report = postmortem({
  side: "UP",
  outcome: "DOWN",
  pUp: 0.7,
  pMarket: 0.6,
  confidence: 0.7,
  decisionAt: "2026-12-31T00:03:00+00:00",
  elapsed: 180,
  priceToBeat: 100,
  livePrice: 101,
  finalPrice: 99,
  askUp: 0.55,
  askDown: 0.47,
  weights: [0, 0.2, 0, 0],
  feats: [1, 1, 0, 0.4],
  pnl: -0.56,
});
assert.equal(report.verdict, "loss");
console.log("decide tests ok");
