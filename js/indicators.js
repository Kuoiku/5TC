/* Librería reducida de indicadores que utiliza 5TC sobre velas BTC OHLCV.
   Filas: [timestamp UTC segundos, open, high, low, close, volume]. */
function sma(values, period) {
  const out = new Array(values.length).fill(null);
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= period) sum -= values[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}
function ema(values, period) {
  const out = new Array(values.length).fill(null), k = 2 / (period + 1);
  let seed = 0, current = null;
  for (let i = 0; i < values.length; i++) {
    if (i < period) {
      seed += values[i];
      if (i === period - 1) current = seed / period;
    } else current = values[i] * k + current * (1 - k);
    out[i] = current;
  }
  return out;
}
function rsi(values, period = 14) {
  const out = new Array(values.length).fill(null);
  if (values.length <= period) return out;
  let gain = 0, loss = 0;
  for (let i = 1; i <= period; i++) {
    const delta = values[i] - values[i - 1];
    gain += Math.max(delta, 0); loss += Math.max(-delta, 0);
  }
  gain /= period; loss /= period;
  out[period] = gain === 0 && loss === 0 ? 50 : 100 - 100 / (1 + gain / (loss || 1e-12));
  for (let i = period + 1; i < values.length; i++) {
    const delta = values[i] - values[i - 1];
    gain = (gain * (period - 1) + Math.max(delta, 0)) / period;
    loss = (loss * (period - 1) + Math.max(-delta, 0)) / period;
    out[i] = gain === 0 && loss === 0 ? 50 : 100 - 100 / (1 + gain / (loss || 1e-12));
  }
  return out;
}
function macd(values, fast = 12, slow = 26, signalPeriod = 9) {
  const f = ema(values, fast), s = ema(values, slow);
  const line = values.map((_, i) => f[i] != null && s[i] != null ? f[i] - s[i] : null);
  const valid = line.map((v, i) => [i, v]).filter(x => x[1] != null);
  const signalValues = ema(valid.map(x => x[1]), signalPeriod);
  const signal = new Array(values.length).fill(null);
  valid.forEach((x, i) => { signal[x[0]] = signalValues[i]; });
  const hist = line.map((v, i) => v != null && signal[i] != null ? v - signal[i] : null);
  return {line, signal, hist};
}
function trueRanges(rows) {
  const tr = [];
  for (let i = 1; i < rows.length; i++) {
    const h = rows[i][2], l = rows[i][3], pc = rows[i - 1][4];
    if (![h, l, pc].every(Number.isFinite)) continue;
    tr.push(Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)));
  }
  return tr;
}
function atr(rows, period = 14) {
  const tr = trueRanges(rows);
  if (tr.length < period) return null;
  let value = tr.slice(0, period).reduce((a, b) => a + b, 0) / period;
  for (let i = period; i < tr.length; i++) value = (value * (period - 1) + tr[i]) / period;
  return value;
}
function bollinger(values, period = 20, multiplier = 2) {
  const mid = sma(values, period), upper = new Array(values.length).fill(null), lower = new Array(values.length).fill(null);
  for (let i = period - 1; i < values.length; i++) {
    let sum = 0;
    for (let j = i - period + 1; j <= i; j++) sum += (values[j] - mid[i]) ** 2;
    const deviation = Math.sqrt(sum / period);
    upper[i] = mid[i] + multiplier * deviation;
    lower[i] = mid[i] - multiplier * deviation;
  }
  return {mid, upper, lower};
}
function adx(rows, period = 14) {
  if (rows.length < period * 2 + 1) return null;
  const plus = new Array(rows.length).fill(null), minus = new Array(rows.length).fill(null), dx = [];
  let trSum = 0, plusSum = 0, minusSum = 0;
  for (let i = 1; i < rows.length; i++) {
    const high = rows[i][2], low = rows[i][3], prevHigh = rows[i - 1][2], prevLow = rows[i - 1][3], prevClose = rows[i - 1][4];
    if (![high, low, prevHigh, prevLow, prevClose].every(Number.isFinite)) continue;
    const tr = Math.max(high - low, Math.abs(high - prevClose), Math.abs(low - prevClose));
    const pDM = high - prevHigh > prevLow - low && high > prevHigh ? high - prevHigh : 0;
    const mDM = prevLow - low > high - prevHigh && low < prevLow ? prevLow - low : 0;
    if (i <= period) { trSum += tr; plusSum += pDM; minusSum += mDM; }
    else { trSum = trSum - trSum / period + tr; plusSum = plusSum - plusSum / period + pDM; minusSum = minusSum - minusSum / period + mDM; }
    if (i >= period) {
      plus[i] = 100 * plusSum / (trSum || 1e-12);
      minus[i] = 100 * minusSum / (trSum || 1e-12);
      dx.push({i, value: 100 * Math.abs(plus[i] - minus[i]) / ((plus[i] + minus[i]) || 1e-12)});
    }
  }
  const adxValues = new Array(rows.length).fill(null);
  if (dx.length >= period) {
    let value = dx.slice(0, period).reduce((a, x) => a + x.value, 0) / period;
    adxValues[dx[period - 1].i] = value;
    for (let i = period; i < dx.length; i++) { value = (value * (period - 1) + dx[i].value) / period; adxValues[dx[i].i] = value; }
  }
  return {adx: adxValues, plus, minus};
}
const sessionFormatters = Object.create(null);
function sessionDate(unixSeconds, timeZone) {
  const zone = timeZone || 'America/Costa_Rica';
  const ms = unixSeconds * 1000;
  try {
    if (!sessionFormatters[zone]) {
      sessionFormatters[zone] = new Intl.DateTimeFormat('en-CA', {
        timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'
      });
    }
    return sessionFormatters[zone].format(new Date(ms));
  } catch (_) {
    return new Date(ms).toISOString().slice(0, 10);
  }
}
function vwap(rows, timeZone) {
  if (!rows || !rows.some(r => r[5] != null)) return null;
  const zone = timeZone || 'America/Costa_Rica';
  const out = new Array(rows.length).fill(null);
  let day = null, cumulativePV = 0, cumulativeVolume = 0;
  rows.forEach((r, i) => {
    const date = sessionDate(r[0], zone);
    if (date !== day) { day = date; cumulativePV = 0; cumulativeVolume = 0; }
    const typical = (r[2] + r[3] + r[4]) / 3, volume = r[5] || 0;
    if (!Number.isFinite(typical) || !Number.isFinite(volume)) return;
    cumulativePV += typical * volume; cumulativeVolume += volume;
    out[i] = cumulativeVolume ? cumulativePV / cumulativeVolume : null;
  });
  return out;
}
