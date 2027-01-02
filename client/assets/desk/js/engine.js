/* 5TC engine — funciones puras.
   El resultado es un sesgo heurístico, no una probabilidad ni una orden.
   Funding, open interest y Fear & Greed no votan: son contexto lento. */
(function (root) {
  'use strict';
  const WEIGHTS = Object.freeze({
    trend5: 22,
    trend15: 12,
    trend1h: 8,
    momentum3m: 14,
    rsi: 11,
    macd: 9,
    volume: 8,
    flow: 8,
    book: 5
  });
  const THRESHOLD = 18;
  const MIN_COVERAGE = 48;
  const EMA_ATR_SCALE = 13;
  const MOMENTUM_BARS = 3;
  const MOMENTUM_SCALE = 0.0012;
  const MIN_FLOW_NOTIONAL = 50000;
  const MIN_BOOK_DEPTH_USD = 50000;
  const MAX_SPREAD = 0.04;
  const EXPENSIVE_ASK = 0.62;
  const MIN_QUOTE_COHERENCE = 0.9;
  const MAX_QUOTE_COHERENCE = 1.2;
  const MAX_QUOTE_AGE_MS = 15000;
  const MIN_SECONDS_LEFT = 20;

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const valid = v => Number.isFinite(v);
  const latest = a => a && a.length ? a[a.length - 1] : null;

  function indicators() {
    const g = root;
    return { ema: g.ema, rsi: g.rsi, macd: g.macd, atr: g.atr, adx: g.adx };
  }

  function closedRows(rows, intervalSec, nowSec) {
    if (!Array.isArray(rows) || !valid(intervalSec) || !valid(nowSec)) return [];
    return rows.filter(r => Array.isArray(r) && valid(r[0]) && r[0] + intervalSec <= nowSec + 1e-9);
  }

  function windowStartSec(nowMs) {
    if (!valid(nowMs)) return null;
    return Math.floor(nowMs / 300000) * 300;
  }

  function polymarketSlug(nowMs) {
    const start = windowStartSec(nowMs);
    return start == null ? null : 'btc-updown-5m-' + start;
  }

  function emaTrendUnit(fast, slow, atrValue) {
    if (!valid(fast) || !valid(slow) || !valid(atrValue) || atrValue <= 0) return null;
    return clamp(((fast - slow) / atrValue) * EMA_ATR_SCALE, -1, 1);
  }

  function mean(values) {
    if (!values.length) return null;
    return values.reduce((s, v) => s + v, 0) / values.length;
  }

  function volumeConfirmation(closed5) {
    if (!Array.isArray(closed5) || closed5.length < 6) return { value: null, volRatio: null };
    const last = closed5[closed5.length - 1];
    const prev = closed5[closed5.length - 2];
    const sample = closed5.slice(-21, -1);
    const avg = mean(sample.map(r => r[5] || 0));
    if (!avg || avg <= 0 || !(prev[4] > 0) || !(last[4] > 0)) return { value: null, volRatio: null };
    const volRatio = last[5] / avg;
    const ret = last[4] / prev[4] - 1;
    const atrValue = indicators().atr(closed5, 14);
    if (!valid(atrValue) || atrValue <= 0) return { value: null, volRatio };
    const dirStrength = clamp(ret / (atrValue / last[4]), -1, 1);
    const boost = clamp((volRatio - 1) / 1.5, 0, 1);
    return { value: dirStrength * boost, volRatio, ret };
  }

  function flowFromTrades(trades, nowMs) {
    let buy = 0, sell = 0, n = 0;
    for (const t of trades || []) {
      if (!t || !valid(t.t) || !valid(t.q) || !valid(t.p)) continue;
      if (nowMs - t.t > 300000 || t.q <= 0 || t.p <= 0) continue;
      const notional = t.q * t.p;
      if (t.side === 'buy') buy += notional;
      else sell += notional;
      n += 1;
    }
    const total = buy + sell;
    const value = total >= MIN_FLOW_NOTIONAL ? clamp((buy - sell) / total, -1, 1) : null;
    return { value, buy, sell, total, trades: n, votes: value != null };
  }

  function createFlowWindow(windowMs = 300000) {
    const items = [];
    let buy = 0, sell = 0;
    function prune(nowMs) {
      while (items.length && nowMs - items[0].t > windowMs) {
        const old = items.shift();
        if (old.side === 'buy') buy -= old.notional;
        else sell -= old.notional;
      }
      if (buy < 0) buy = 0;
      if (sell < 0) sell = 0;
    }
    return {
      add(trade, nowMs) {
        if (!trade || !valid(trade.t) || !valid(trade.q) || !valid(trade.p) || trade.q <= 0 || trade.p <= 0) return;
        const notional = trade.q * trade.p;
        items.push({ t: trade.t, side: trade.side === 'buy' ? 'buy' : 'sell', notional });
        if (trade.side === 'buy') buy += notional;
        else sell += notional;
        prune(nowMs == null ? trade.t : nowMs);
      },
      snapshot(nowMs) {
        prune(nowMs);
        const total = buy + sell;
        const value = total >= MIN_FLOW_NOTIONAL ? clamp((buy - sell) / total, -1, 1) : null;
        return { value, buy, sell, total, trades: items.length, votes: value != null };
      },
      reset() {
        items.length = 0;
        buy = 0;
        sell = 0;
      }
    };
  }

  function bookUnit(book) {
    if (!book) return { value: null, depth: 0, votes: false };
    const bid = valid(book.bidUSD) ? book.bidUSD : 0;
    const ask = valid(book.askUSD) ? book.askUSD : 0;
    const depth = bid + ask;
    const imbalance = book.imbalance;
    if (!valid(imbalance) || depth < MIN_BOOK_DEPTH_USD) return { value: null, depth, votes: false };
    return { value: clamp(imbalance, -1, 1), depth, votes: true };
  }

  function pushFeature(features, name, weight, value) {
    if (!valid(value)) return;
    features.push({ name, weight, value: clamp(value, -1, 1) });
  }

  function computeBias(input) {
    const src = input || {};
    const ind = indicators();
    const one = src.closed1m || [];
    const five = src.closed5m || [];
    const fifteen = src.closed15m || [];
    const hour = src.closed1h || [];
    const fresh = src.fresh === true;
    if (one.length < 35 || five.length < 55) {
      return {
        direction: 'WAIT', score: null, rawScore: null, adjusted: null, features: [],
        reason: 'Se necesita más histórico de velas cerradas para calcular una lectura mínima.',
        status: 'Histórico insuficiente', blocked: true, stale: !fresh, coverage: 0,
        adx: null, volumeRatio: null
      };
    }
    const c1 = one.map(r => r[4]);
    const c5 = five.map(r => r[4]);
    const c15 = fifteen.map(r => r[4]);
    const c60 = hour.map(r => r[4]);
    const atr5 = ind.atr(five, 14);
    const atr15 = fifteen.length >= 20 ? ind.atr(fifteen, 14) : null;
    const atr60 = hour.length >= 20 ? ind.atr(hour, 14) : null;
    const e5f = latest(ind.ema(c5, 9)), e5s = latest(ind.ema(c5, 21));
    const e15f = c15.length >= 30 ? latest(ind.ema(c15, 9)) : null;
    const e15s = c15.length >= 30 ? latest(ind.ema(c15, 21)) : null;
    const e1hf = c60.length >= 30 ? latest(ind.ema(c60, 9)) : null;
    const e1hs = c60.length >= 30 ? latest(ind.ema(c60, 21)) : null;
    const r1 = latest(ind.rsi(c1, 14));
    const mac = ind.macd(c1, 12, 26, 9);
    const mh = latest(mac.hist);
    const ad = ind.adx(five, 14);
    const adxV = latest(ad && ad.adx);
    const vol = volumeConfirmation(five);
    const flow = src.flow && typeof src.flow === 'object' && valid(src.flow.buy) && valid(src.flow.sell)
      ? src.flow
      : flowFromTrades(src.trades, src.nowMs || 0);
    const flowValue = valid(flow.value) ? flow.value : (valid(flow.buy) && valid(flow.sell) && (flow.buy + flow.sell) >= MIN_FLOW_NOTIONAL
      ? clamp((flow.buy - flow.sell) / (flow.buy + flow.sell), -1, 1) : null);
    const book = bookUnit(src.book);
    const ref = c1[c1.length - 1];
    const base = c1[c1.length - 1 - MOMENTUM_BARS];
    const roc = valid(ref) && valid(base) && base > 0 ? ref / base - 1 : null;

    const features = [];
    pushFeature(features, 'Tendencia 5m', WEIGHTS.trend5, emaTrendUnit(e5f, e5s, atr5));
    pushFeature(features, 'Tendencia 15m', WEIGHTS.trend15, emaTrendUnit(e15f, e15s, atr15));
    pushFeature(features, 'Tendencia 1h', WEIGHTS.trend1h, emaTrendUnit(e1hf, e1hs, atr60));
    pushFeature(features, 'Momentum 3m', WEIGHTS.momentum3m, valid(roc) ? clamp(roc / MOMENTUM_SCALE, -1, 1) : null);
    pushFeature(features, 'RSI 14', WEIGHTS.rsi, valid(r1) ? clamp((r1 - 50) / 22, -1, 1) : null);
    pushFeature(features, 'MACD 1m', WEIGHTS.macd, valid(mh) && valid(ref) ? clamp(mh / (ref * 0.00023), -1, 1) : null);
    pushFeature(features, 'Volumen 5m cerrado', WEIGHTS.volume, vol.value);
    pushFeature(features, 'Flujo spot 5m', WEIGHTS.flow, flowValue);
    pushFeature(features, 'Libro spot', WEIGHTS.book, book.value);

    const coverage = features.reduce((s, f) => s + f.weight, 0);
    if (!fresh) {
      return {
        direction: 'WAIT', score: null, rawScore: null, adjusted: null, features, coverage,
        reason: 'El precio no está actualizado. La señal queda bloqueada hasta recuperar datos vigentes.',
        status: 'Feed desactualizado', blocked: true, stale: true, adx: valid(adxV) ? adxV : null,
        volumeRatio: vol.volRatio
      };
    }
    if (coverage < MIN_COVERAGE) {
      return {
        direction: 'WAIT', score: null, rawScore: null, adjusted: null, features, coverage,
        reason: 'Faltan factores independientes. No se rellena la dirección con los que sí están.',
        status: 'Cobertura insuficiente', blocked: true, stale: false, adx: valid(adxV) ? adxV : null,
        volumeRatio: vol.volRatio
      };
    }
    const raw = features.reduce((s, f) => s + f.weight * f.value, 0) / coverage * 100;
    const adxFactor = valid(adxV) ? clamp(adxV / 25, 0.35, 1) : 0.65;
    const adjusted = raw * (0.78 + 0.22 * adxFactor);
    const direction = adjusted >= THRESHOLD ? 'UP' : adjusted <= -THRESHOLD ? 'DOWN' : 'WAIT';
    const ranked = [...features].sort((a, b) => Math.abs(b.value * b.weight) - Math.abs(a.value * a.weight));
    const strongest = ranked.slice(0, 2).map(f => f.name).join(' + ');
    const reason = direction === 'WAIT'
      ? 'Los factores no salen de la banda ±' + THRESHOLD + '. Sin ventaja direccional clara, no hay sesgo.'
      : (direction === 'UP' ? 'Sesgo alcista' : 'Sesgo bajista') + ' apoyado sobre todo por ' + strongest + '. No es una probabilidad ni el precio de resolución.';
    return {
      direction, score: adjusted, rawScore: raw, adjusted, features, coverage,
      reason, status: features.length + ' factores · ADX ' + (valid(adxV) ? adxV.toFixed(1) : '—'),
      blocked: false, stale: false, adx: valid(adxV) ? adxV : null, volumeRatio: vol.volRatio
    };
  }

  function sideQuote(q) {
    const bid = q && valid(Number(q.bid)) ? Number(q.bid) : null;
    const ask = q && valid(Number(q.ask)) ? Number(q.ask) : null;
    const bidSize = q && valid(Number(q.bidSize)) ? Number(q.bidSize) : null;
    const askSize = q && valid(Number(q.askSize)) ? Number(q.askSize) : null;
    const spread = bid != null && ask != null ? ask - bid : null;
    const mid = bid != null && ask != null ? (bid + ask) / 2 : null;
    const crossed = spread != null && spread < 0;
    return { bid, ask, bidSize, askSize, spread, mid, crossed };
  }

  function marketMicro(poly) {
    const up = sideQuote(poly && poly.up);
    const down = sideQuote(poly && poly.down);
    const askSum = up.ask != null && down.ask != null ? up.ask + down.ask : null;
    const coherent = askSum != null && askSum >= MIN_QUOTE_COHERENCE && askSum <= MAX_QUOTE_COHERENCE && !up.crossed && !down.crossed;
    return { up, down, askSum, coherent };
  }

  function feeLabel(fees) {
    if (!fees || typeof fees !== 'object') return { text: 'Comisión no informada por el mercado.', known: false };
    if (fees.feesEnabled === false) return { text: 'El mercado informa la comisión desactivada.', known: true };
    const schedule = fees.feeSchedule && typeof fees.feeSchedule === 'object' ? fees.feeSchedule : null;
    const rate = schedule ? Number(schedule.rate) : NaN;
    if (!schedule || !Number.isFinite(rate)) {
      return { text: 'Sin esquema de comisión utilizable. No se inventa un coste.', known: false };
    }
    const exponent = Number(schedule.exponent);
    const rebate = Number(schedule.rebateRate);
    const who = schedule.takerOnly === false ? 'maker y taker' : 'solo taker';
    let text = 'Esquema ' + (fees.feeType || 'del mercado') + ': rate ' + rate + ' · exponente ' + (Number.isFinite(exponent) ? exponent : '—') + ' · ' + who;
    if (Number.isFinite(rebate)) text += ' · rebate ' + rebate;
    text += '. No se convierte a dólares ni se resta de un EV: la fórmula de cobro no está reproducida aquí.';
    return { text, known: true };
  }

  function decide(input) {
    const src = input || {};
    const bias = src.bias || { direction: 'WAIT', blocked: true };
    const micro = src.micro || marketMicro(src.polymarket);
    const blockers = [];
    if (!bias || bias.direction === 'WAIT' || bias.blocked) {
      blockers.push(bias && bias.reason ? bias.reason : 'El heurístico está en WAIT.');
    }
    if (!src.polymarket || src.polymarket.found === false || src.polymarket.error) {
      blockers.push('No hay mercado Polymarket utilizable para esta ventana.');
    } else if (src.polymarket.acceptingOrders === false) {
      blockers.push('El mercado informa que no acepta órdenes.');
    }
    if (micro.up.ask == null || micro.down.ask == null) blockers.push('Falta el ask ejecutable de UP o de DOWN.');
    if (micro.up.crossed || micro.down.crossed) blockers.push('Libro cruzado (ask por debajo del bid). La cotización no es operable.');
    if (micro.askSum != null && !micro.coherent) blockers.push('Los asks de UP y DOWN no suman cerca de 1. Los libros no son coherentes.');
    const side = bias && bias.direction === 'DOWN' ? micro.down : micro.up;
    if (side.spread == null) blockers.push('Spread desconocido en el lado relevante.');
    else if (side.spread > MAX_SPREAD) blockers.push('Spread ' + (side.spread * 100).toFixed(1) + '¢ supera el máximo de ' + (MAX_SPREAD * 100).toFixed(0) + '¢. Cruzarlo se come el margen.');
    if (!valid(src.quoteAgeMs)) blockers.push('No hay marca de tiempo de la cotización de Polymarket.');
    else if (src.quoteAgeMs > MAX_QUOTE_AGE_MS) blockers.push('La cotización de Polymarket tiene más de 15 segundos.');
    if (!valid(src.secondsLeft)) blockers.push('No se pudo leer el tiempo restante de la ventana.');
    else if (src.secondsLeft < MIN_SECONDS_LEFT) blockers.push('Quedan menos de 20 segundos de ventana. No hay tiempo de ejecución.');
    let disagreement = null;
    if (bias && !bias.blocked && bias.direction === 'UP' && micro.up.ask != null && micro.up.ask >= EXPENSIVE_ASK) {
      disagreement = 'UP ya se compra a ' + (micro.up.ask * 100).toFixed(1) + '¢ o más. El sesgo alcista no dice que ese precio tenga valor.';
      blockers.push(disagreement);
    } else if (bias && !bias.blocked && bias.direction === 'DOWN' && micro.down.ask != null && micro.down.ask >= EXPENSIVE_ASK) {
      disagreement = 'DOWN ya se compra a ' + (micro.down.ask * 100).toFixed(1) + '¢ o más. El sesgo bajista no justifica pagar ese ask.';
      blockers.push(disagreement);
    } else if (bias && !bias.blocked && bias.direction !== 'WAIT' && micro.up.mid != null) {
      const marketLean = micro.up.mid - 0.5;
      const modelUp = bias.direction === 'UP';
      if (Math.abs(marketLean) >= 0.04 && ((marketLean > 0 && !modelUp) || (marketLean < 0 && modelUp))) {
        disagreement = 'El heurístico y el mid del mercado apuntan a lados distintos. Sin probabilidad calibrada, esa discrepancia no es una compra.';
        blockers.push(disagreement);
      }
    }
    const actionable = blockers.length === 0 && bias && (bias.direction === 'UP' || bias.direction === 'DOWN') && !bias.blocked;
    const spreadCost = side.spread != null ? side.spread / 2 : null;
    return {
      action: actionable ? 'VIGILAR' : 'ABSTENERSE',
      blockers,
      caveat: 'EV no calculable: el score no es una P(UP) calibrada. Sin esa probabilidad no hay valor esperado.',
      disagreement,
      micro,
      spreadCost,
      fee: feeLabel(src.polymarket && src.polymarket.fees),
      executable: {
        buyUp: micro.up.ask,
        sellUp: micro.up.bid,
        buyDown: micro.down.ask,
        sellDown: micro.down.bid
      }
    };
  }


  // Probabilidad experimental basada en barrera, precio, volatilidad y tiempo.
  // La barrera Binance es solo una aproximación: no sustituye el TWAP Chainlink.
  function normCdf(z) {
    const t = 1 / (1 + 0.2316419 * Math.abs(z));
    const d = 0.3989423 * Math.exp(-z * z / 2);
    const p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
    return z > 0 ? 1 - p : p;
  }
  function probUp({price, strike, sigma1m, secsLeft, avgSoFar = price, k = 0.94}) {
    if (![price, strike, sigma1m, secsLeft, avgSoFar, k].every(valid) || price <= 0 || strike <= 0 || sigma1m < 0 || secsLeft < 0 || secsLeft > 300) return null;
    const s = k * sigma1m / Math.sqrt(60);
    let mean = price, sd;
    if (secsLeft >= 60) sd = s * Math.sqrt(Math.max(0, secsLeft - 40));
    else {
      mean = (avgSoFar * (60 - secsLeft) + price * secsLeft) / 60;
      sd = s * Math.sqrt(secsLeft ** 3 / 10800);
    }
    return normCdf((mean - strike) / Math.max(sd, 1e-9));
  }
  function feeCost(ask) {
    return valid(ask) && ask >= 0 && ask <= 1 ? ask + 0.05 * ask * (1 - ask) : null;
  }
  function tradeEvaluation({pUp, askUp, askDown, calibrated = false, quoteAgeMs, distance, sigma1m, officialStrike = false, officialPrice, geoblocked = false, priceAgeMs}) {
    const costUp = feeCost(askUp), costDown = feeCost(askDown);
    const edgeUp = valid(pUp) && costUp != null ? pUp - costUp : null;
    const edgeDown = valid(pUp) && costDown != null ? (1 - pUp) - costDown : null;
    let candidate = edgeUp != null && edgeUp >= 0.03 ? 'UP' : edgeDown != null && edgeDown >= 0.03 ? 'DOWN' : 'NO APOSTAR';
    const blockers = [];
    if (!valid(pUp)) blockers.push('Probabilidad no disponible: falta precio, barrera o volatilidad.');
    if (!valid(quoteAgeMs) || quoteAgeMs > 5000) blockers.push('Cotización con más de 5 segundos o sin marca de tiempo.');
    if (valid(priceAgeMs) && priceAgeMs > 5000) blockers.push('El precio de referencia tiene más de 5 segundos.');
    if (!officialStrike) blockers.push('La barrera todavía no es el price to beat oficial de Gamma.');
    if (officialPrice === false) blockers.push('Falta el TWAP Chainlink público de Polymarket.');
    if (valid(distance) && valid(sigma1m) && Math.abs(distance) < Math.max(8, 0.25 * sigma1m)) {
      blockers.push('Distancia pequeña frente a la barrera: no se recomienda apostar.');
      candidate = 'NO APOSTAR';
    }
    if (geoblocked) blockers.push('Polymarket restringe operar desde la ubicación comprobada.');
    if (!calibrated) blockers.push('Modelo experimental sin calibración fuera de muestra: operación real deshabilitada.');
    return {candidate, action: blockers.length ? 'ABSTENERSE' : candidate, costUp, costDown, edgeUp, edgeDown, blockers};
  }

  function parseGdeltDate(s) {
    if (!s) return null;
    const text = String(s).trim();
    if (/^\d{14}$/.test(text)) {
      return Date.UTC(+text.slice(0, 4), +text.slice(4, 6) - 1, +text.slice(6, 8), +text.slice(8, 10), +text.slice(10, 12), +text.slice(12, 14));
    }
    const g = /^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/.exec(text);
    if (g) return Date.UTC(+g[1], +g[2] - 1, +g[3], +g[4], +g[5], +g[6]);
    const parsed = Date.parse(text);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function candleFresh(rows, intervalSec, nowSec, maxAgeSec) {
    if (!Array.isArray(rows) || !rows.length || !valid(nowSec)) return false;
    const last = rows[rows.length - 1];
    if (!last || !valid(last[0])) return false;
    return nowSec - last[0] <= maxAgeSec;
  }

  function minuteThreeDue(nowMs, windowStartSec) {
    return Number(nowMs) >= (Number(windowStartSec) + 180) * 1000;
  }

  function windowReading(nowMs, board) {
    const start = windowStartSec(nowMs);
    if (!board || Number(board.windowStart) !== start) {
      return {action: 'WAIT', confidence: null, current: false, early: false, lockSecond: null};
    }
    const elapsed = Math.floor(nowMs / 1000) - start;
    const locked = !!board.locked;
    if (locked && (board.decision === 'UP' || board.decision === 'DOWN') && elapsed < 300) {
      const confidence = Number(board.confidence);
      const lockSecond = Number(board.decisionElapsed);
      const knownSecond = Number.isFinite(lockSecond) ? lockSecond : null;
      const early = board.earlyLock === true || (knownSecond != null && knownSecond < 180);
      return {action: board.decision, confidence: Number.isFinite(confidence) ? confidence : null, current: true, early, lockSecond: knownSecond};
    }
    if (elapsed < 180) return {action: 'WAIT', confidence: null, current: true, early: false, lockSecond: null};
    return {action: 'sin dato', confidence: null, current: true, early: false, lockSecond: null};
  }

  function windowMovePct(live, beat) {
    const price = Number(live);
    const barrier = Number(beat);
    if (!Number.isFinite(price) || price <= 0 || !Number.isFinite(barrier) || barrier <= 0) return null;
    return (price - barrier) / barrier * 100;
  }

  root.FiveTC = {
    WEIGHTS, THRESHOLD, MIN_COVERAGE, EMA_ATR_SCALE, MOMENTUM_BARS, MOMENTUM_SCALE,
    MIN_FLOW_NOTIONAL, MIN_BOOK_DEPTH_USD, MAX_SPREAD, EXPENSIVE_ASK, MAX_QUOTE_AGE_MS, MIN_SECONDS_LEFT,
    closedRows, windowStartSec, polymarketSlug, emaTrendUnit, volumeConfirmation, flowFromTrades, createFlowWindow, bookUnit,
    computeBias, marketMicro, decide, feeLabel, probUp, feeCost, tradeEvaluation, parseGdeltDate, candleFresh, minuteThreeDue, windowReading, windowMovePct
  };
})(typeof globalThis !== 'undefined' ? globalThis : this);
