import assert from "node:assert/strict";
import { blankWeights, edgeMin, evaluate, features, marketProb, MAX_STEP, predict, update } from "../lib/learn.mjs";

function row(start, outcome, pUp, askUp, askDown, spot = 100) {
  return {
    window_start: start,
    recorded_at: "2026-12-31T00:00:20+00:00",
    p_up: pUp,
    ask_up: askUp,
    ask_down: askDown,
    bid_up: Math.max(0.01, askUp - 0.01),
    bid_down: Math.max(0.01, askDown - 0.01),
    spread_up: 0.01,
    spot,
    strike: 100,
    price_to_beat: 100,
    outcome,
  };
}

const first = row(1000, "UP", 0.9, 0.4, 0.62, 101);
const market = marketProb(first);
assert.equal(predict(blankWeights(), features(first), market, 0), market);

const weights = blankWeights();
const before = predict(weights, features(first), market, 4);
const after = predict(update(weights, features(first), market, 1, 4), features(first), market, 5);
assert.notEqual(before, after);
assert.equal(before, predict(weights, features(first), market, 4));

const capped = update([0, 0, 0, 0], [1, 1, 1, 1], 0.5, 0, 0);
for (const value of capped) assert.ok(Math.abs(value) <= MAX_STEP + 1e-12);
assert.ok(edgeMin(0) > edgeMin(1500) && edgeMin(1500) > edgeMin(3000));

let walk = blankWeights();
const forecasts = [];
for (let i = 0; i < 30; i++) {
  const item = row(1000 + i * 300, i % 2 === 0 ? "UP" : "DOWN", 0.55, 0.48, 0.54);
  const m = marketProb(item);
  const p = predict(walk, features(item), m, i);
  forecasts.push({ ...item, p_learned: p, p_market: m });
  walk = update(walk, features(item), m, item.outcome === "UP" ? 1 : 0, i);
}
const stats = evaluate(forecasts);
assert.equal(stats.gateOpen, false);
assert.equal(stats.windowsLearned, 30);
assert.equal(stats.targetWindows, 3000);
assert.ok(stats.gateReasons.length > 0);

const shadowForecasts = Array.from({ length: 50 }, (_, i) => {
  const outcome = i % 2 === 0 ? "UP" : "DOWN";
  return {
    outcome,
    p_learned: outcome === "UP" ? 0.92 : 0.08,
    p_market: outcome === "UP" ? 0.55 : 0.45,
    ask_up: 0.40,
    ask_down: 0.40,
    decision: "ABSTENERSE",
    shadow_side: outcome,
  };
});
const shadowStats = evaluate(shadowForecasts);
assert.equal(shadowStats.recommendedN, 50);
assert.equal(shadowStats.gateOpen, false);

const legacy = evaluate([{
  outcome: "UP", p_learned: 0.92, p_market: 0.55, ask_up: 0.40, ask_down: 0.62, decision: "ABSTENERSE",
}]);
assert.equal(legacy.recommendedN, 1);

const long = Array.from({ length: 3000 }, (_, i) => {
  const outcome = i % 2 === 0 ? "UP" : "DOWN";
  return {
    outcome,
    p_learned: outcome === "UP" ? 0.93 : 0.07,
    p_market: outcome === "UP" ? 0.58 : 0.42,
    ask_up: 0.42,
    ask_down: 0.42,
    decision: "ABSTENERSE",
    shadow_side: outcome,
  };
});
const opened = evaluate(long);
assert.equal(opened.windowsLearned, 3000);
assert.ok(opened.recommendedN >= 40);
assert.equal(opened.gateOpen, true);
console.log("test_learn.mjs: assertions passed");
