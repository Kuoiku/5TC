const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const root = pathDir();
vm.runInThisContext(fs.readFileSync(root + '/js/indicators.js', 'utf8'));
vm.runInThisContext(fs.readFileSync(root + '/js/engine.js', 'utf8'));
const F = globalThis.FiveTC;

function pathDir() { return require('path').join(__dirname, '..'); }

function trendRows(n, step, start) {
  const rows = [];
  for (let i = 0; i < n; i++) {
    const c = start + i * step;
    rows.push([1_700_000_000 + i * 60, c - 0.2, c + 0.3, c - 0.4, c, 12]);
  }
  return rows;
}
function flatRows(n, close, vol, lastClose, lastVol) {
  const rows = [];
  for (let i = 0; i < n; i++) {
    const c = i === n - 1 ? lastClose : close;
    const v = i === n - 1 ? lastVol : vol;
    rows.push([1_700_000_000 + i * 300, c, c + 0.5, c - 0.5, c, v]);
  }
  return rows;
}

assert.strictEqual(F.closedRows([[1000, 1, 1, 1, 1, 1], [1060, 1, 1, 1, 1, 1]], 60, 1060).length, 1);
assert.strictEqual(F.windowStartSec(599999), 300);
const lockedUp = {windowStart: 300, locked: true, decision: 'UP', confidence: 0.62};
assert.deepStrictEqual(F.windowReading(599999, lockedUp), {action: 'UP', confidence: 0.62, current: true, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(600000, lockedUp), {action: 'WAIT', confidence: null, current: false, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(600001, lockedUp), {action: 'WAIT', confidence: null, current: false, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(450000, {windowStart: 300, locked: false, decision: 'WAIT', confidence: null}), {action: 'WAIT', confidence: null, current: true, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(450000, {windowStart: 300, locked: true, decision: 'DOWN', confidence: 0.989, decisionElapsed: 94, earlyLock: true}), {action: 'DOWN', confidence: 0.989, current: true, early: true, lockSecond: 94});
assert.deepStrictEqual(F.windowReading(480000, {windowStart: 300, locked: true, decision: 'UP', confidence: 0.62}), {action: 'UP', confidence: 0.62, current: true, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(480000, {windowStart: 300, locked: true, decision: 'DOWN', confidence: 0.57}), {action: 'DOWN', confidence: 0.57, current: true, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(480000, {windowStart: 300, locked: true, decision: 'DOWN', confidence: 0.989}), {action: 'DOWN', confidence: 0.989, current: true, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(480000, {windowStart: 300, locked: true, decision: 'UP', confidence: 0.989}), {action: 'UP', confidence: 0.989, current: true, early: false, lockSecond: null});
assert.deepStrictEqual(F.windowReading(480000, {windowStart: 300, locked: false, decision: 'WAIT', confidence: null}), {action: 'sin dato', confidence: null, current: true, early: false, lockSecond: null});
assert.strictEqual(F.minuteThreeDue(479999, 300), false);
assert.strictEqual(F.minuteThreeDue(480000, 300), true);
assert.deepStrictEqual(F.windowReading(480000, {windowStart: 300, locked: true, decision: 'UP', confidence: 0.62, decisionElapsed: 180}), {action: 'UP', confidence: 0.62, current: true, early: false, lockSecond: 180});
assert.strictEqual(F.polymarketSlug(300000), 'btc-updown-5m-300');
assert.strictEqual(F.windowStartSec(1_700_000_123_000), Math.floor(1_700_000_123_000 / 300000) * 300);
assert.ok(Math.abs(F.windowMovePct(47085.83, 47108.39) - ((47085.83 - 47108.39) / 47108.39 * 100)) < 1e-9);
assert.ok(F.windowMovePct(47120, 47100) > 0);
assert.strictEqual(F.windowMovePct(47085.83, null), null);
assert.strictEqual(F.windowMovePct(null, 47108.39), null);
assert.strictEqual(F.windowMovePct(47085.83, 0), null);

assert.strictEqual(F.emaTrendUnit(110, 100, 100), F.emaTrendUnit(11, 10, 10));
assert.ok(Math.abs(F.emaTrendUnit(100.5, 100, 100)) < 0.2);

const noise = F.volumeConfirmation(flatRows(40, 100, 10, 100.01, 80));
assert.ok(Math.abs(noise.value) < 0.05, 'volumen alto con retorno diminuto no debe saturar: ' + noise.value);
const down = F.volumeConfirmation(flatRows(40, 100, 10, 99, 80));
assert.ok(down.value < -0.5, 'caída con volumen alto debe confirmar abajo, no arriba: ' + down.value);

const flow = F.flowFromTrades([{t: 1_000_000, q: 0.01, p: 100, side: 'buy'}], 1_000_000);
assert.strictEqual(flow.value, null);
assert.strictEqual(flow.votes, false);
const sided = F.flowFromTrades([{t: 5_000, q: 1, p: 80000, side: 'sell'}], 5_000);
assert.ok(sided.value < 0 && sided.votes);

assert.strictEqual(F.bookUnit({imbalance: 1, bidUSD: 10, askUSD: 10}).value, null);
assert.strictEqual(F.bookUnit({imbalance: 0.4, bidUSD: 40000, askUSD: 40000}).value, 0.4);

const upInput = {
  closed1m: trendRows(80, 0.8, 100),
  closed5m: trendRows(80, 2, 100),
  closed15m: trendRows(80, 3, 100),
  closed1h: trendRows(80, 4, 100),
  fresh: true,
  flow: {buy: 0, sell: 0, value: null},
  book: null
};
const up = F.computeBias(upInput);
assert.strictEqual(up.direction, 'UP');
assert.ok(up.score > F.THRESHOLD);
assert.ok(up.features.every(f => !/funding|fear|open interest/i.test(f.name)));
assert.ok(up.features.some(f => f.name === 'Momentum 3m'));
const stale = F.computeBias({...upInput, fresh: false});
assert.strictEqual(stale.direction, 'WAIT');
assert.strictEqual(stale.score, null);
assert.strictEqual(stale.blocked, true);

const book = {
  found: true,
  acceptingOrders: true,
  up: {bid: 0.49, ask: 0.51, bidSize: 100, askSize: 90},
  down: {bid: 0.48, ask: 0.50, bidSize: 80, askSize: 70},
  fees: {takerBaseFee: 0, makerBaseFee: 0}
};
const watch = F.decide({bias: up, polymarket: book, quoteAgeMs: 1000, secondsLeft: 140});
assert.strictEqual(watch.action, 'VIGILAR');
assert.ok(/no es una P\(UP\)|no calculable/i.test(watch.caveat));
const abstain = F.decide({bias: {direction: 'WAIT', blocked: true, reason: 'sin sesgo'}, polymarket: book, quoteAgeMs: 1000, secondsLeft: 140});
assert.strictEqual(abstain.action, 'ABSTENERSE');
const expensive = F.decide({
  bias: up,
  polymarket: {...book, up: {bid: 0.68, ask: 0.70, bidSize: 10, askSize: 10}, down: {bid: 0.28, ask: 0.31, bidSize: 10, askSize: 10}},
  quoteAgeMs: 1000,
  secondsLeft: 140
});
assert.strictEqual(expensive.action, 'ABSTENERSE');
const wide = F.decide({
  bias: up,
  polymarket: {...book, up: {bid: 0.40, ask: 0.50, bidSize: 10, askSize: 10}},
  quoteAgeMs: 1000,
  secondsLeft: 140
});
assert.strictEqual(wide.action, 'ABSTENERSE');
const oldQuote = F.decide({bias: up, polymarket: book, quoteAgeMs: 20000, secondsLeft: 140});
assert.strictEqual(oldQuote.action, 'ABSTENERSE');

assert.ok(Math.abs(F.probUp({price: 101, strike: 100, sigma1m: 2, secsLeft: 120}) - 0.62) < 0.1);
assert.ok(F.probUp({price: 90, strike: 100, sigma1m: 2, secsLeft: 15}) < 0.02, 'muy debajo y poco tiempo → P(UP) cercana a 0');
assert.strictEqual(F.feeCost(0.50), 0.5125);
const flowWin = F.createFlowWindow(300000);
flowWin.add({t: 1000, q: 1, p: 60000, side: 'buy'}, 1000);
flowWin.add({t: 2000, q: 1, p: 40000, side: 'sell'}, 2000);
const flowSnap = flowWin.snapshot(2000);
assert.strictEqual(flowSnap.buy, 60000);
assert.strictEqual(flowSnap.sell, 40000);
const flowLater = flowWin.snapshot(302001);
assert.strictEqual(flowLater.total, 0);
const unofficialPrice = F.tradeEvaluation({pUp: 0.8, askUp: 0.5, askDown: 0.5, calibrated: true, quoteAgeMs: 1000, officialStrike: true, officialPrice: false, distance: 40, sigma1m: 20});
assert.strictEqual(unofficialPrice.action, 'ABSTENERSE');
const paperOnly = F.tradeEvaluation({pUp: 0.8, askUp: 0.5, askDown: 0.5, calibrated: false, quoteAgeMs: 1000, officialStrike: true});
assert.strictEqual(paperOnly.candidate, 'UP');
assert.strictEqual(paperOnly.action, 'ABSTENERSE');
const calibrated = F.tradeEvaluation({pUp: 0.8, askUp: 0.5, askDown: 0.5, calibrated: true, quoteAgeMs: 1000, officialStrike: true, distance: 40, sigma1m: 20});
assert.strictEqual(calibrated.action, 'UP');
const stalePaper = F.tradeEvaluation({pUp: 0.8, askUp: 0.5, askDown: 0.5, calibrated: true, quoteAgeMs: 6000, officialStrike: true});
assert.strictEqual(stalePaper.action, 'ABSTENERSE');
const closeCall = F.tradeEvaluation({pUp: 0.8, askUp: 0.4, askDown: 0.6, calibrated: true, quoteAgeMs: 1000, officialStrike: true, distance: 3, sigma1m: 30});
assert.strictEqual(closeCall.candidate, 'NO APOSTAR');
assert.strictEqual(F.candleFresh([[1000, 1, 1, 1, 1, 1]], 60, 1080, 90), true);
assert.strictEqual(F.candleFresh([[1000, 1, 1, 1, 1, 1]], 60, 1200, 90), false);

assert.strictEqual(new Date(F.parseGdeltDate('20260315063000')).toISOString(), '2026-03-15T06:30:00.000Z');
assert.strictEqual(new Date(F.parseGdeltDate('20260315T063000Z')).toISOString(), '2026-03-15T06:30:00.000Z');
assert.ok(/no se convierte a dólares/i.test(F.feeLabel({
  feesEnabled: true,
  feeType: 'crypto_btc_5m_15m_fees',
  feeSchedule: {exponent: 1, rate: 0.05, takerOnly: true, rebateRate: 0.2}
}).text));
assert.strictEqual(F.feeLabel({feesEnabled: false}).known, true);

console.log('test_engine.js: assertions passed');
