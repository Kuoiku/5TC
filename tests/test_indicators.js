const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
vm.runInThisContext(fs.readFileSync(__dirname + '/../js/indicators.js', 'utf8'));

const latest = a => a[a.length - 1];
const close = (a,b,t=1e-6) => assert.ok(Math.abs(a-b) <= t, `${a} != ${b}`);
assert.deepStrictEqual(sma([1,2,3,4],3), [null,null,2,3]);
close(latest(ema([1,2,3,4,5],3)), 4);
const rising = rsi(Array.from({length:20},(_,i)=>100+i),14);
assert.ok(latest(rising) > 99);
const falling = rsi(Array.from({length:20},(_,i)=>120-i),14);
assert.ok(latest(falling) < 1);
const rows = Array.from({length:80},(_,i)=>[i*300,100+i,102+i,99+i,101+i,10+i]);
assert.ok(atr(rows,14) > 0);
const bands = bollinger(rows.map(r=>r[4]),20,2);
assert.ok(latest(bands.upper) > latest(bands.mid));
assert.ok(latest(bands.mid) > latest(bands.lower));
const m = macd(rows.map(r=>r[4]));
assert.ok(Number.isFinite(latest(m.line)) && Number.isFinite(latest(m.signal)));
assert.ok(adx(rows,14));
const cr = vwap([
  [Date.UTC(2026, 2, 15, 5, 59, 0) / 1000, 10, 12, 8, 10, 5],
  [Date.UTC(2026, 2, 15, 6, 0, 0) / 1000, 20, 22, 18, 20, 5]
], 'America/Costa_Rica');
close(cr[0], 10);
close(cr[1], 20);
const utc = vwap([
  [Date.UTC(2026, 2, 15, 5, 59, 0) / 1000, 10, 12, 8, 10, 5],
  [Date.UTC(2026, 2, 15, 6, 0, 0) / 1000, 20, 22, 18, 20, 5]
], 'UTC');
close(utc[1], 15);
console.log('test_indicators.js: assertions passed');
