/** Market-anchored walk-forward learner. See learn.py for the selection notes. */

export const TARGET_WINDOWS = 3000;
export const MIN_WINDOWS = 200;
export const MIN_BETS = 40;
export const MAX_STEP = 0.04;
export const FORGET = 0.998;
export const L2 = 0.03;
export const SHRINK_PRIOR = 60;
export const RECENT = 40;
export const MODEL_NAME = "residuo-sobre-mercado";

function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}
function clip(value, lo, hi) { return Math.max(lo, Math.min(hi, value)); }
function sigmoid(z) {
  if (z >= 0) { const ez = Math.exp(-z); return 1 / (1 + ez); }
  const ez = Math.exp(z); return ez / (1 + ez);
}
function logit(p) {
  const q = clip(p, 0.02, 0.98);
  return Math.log(q / (1 - q));
}
export const HEADLINE_FEE = 0.01; // $0.01 por cada contrato de $1.

export function feeCost(ask) {
  if (ask == null || ask < 0 || ask > 1) return null;
  return ask + HEADLINE_FEE;
}
export function usableAsk(ask) { return ask != null && ask >= 0.05 && ask <= 0.95; }

export function marketProb(row) {
  const bidUp = num(row.bid_up), askUp = num(row.ask_up), bidDown = num(row.bid_down), askDown = num(row.ask_down);
  if (bidUp != null && askUp != null && usableAsk(askUp)) return clip((bidUp + askUp) / 2, 0.02, 0.98);
  if (usableAsk(askUp) && usableAsk(askDown) && askUp + askDown > 0) return clip(askUp / (askUp + askDown), 0.02, 0.98);
  if (usableAsk(askUp)) return clip(askUp, 0.02, 0.98);
  if (bidDown != null && askDown != null && usableAsk(askDown)) return clip(1 - (bidDown + askDown) / 2, 0.02, 0.98);
  return null;
}

function openAsk(ask) { return ask != null && ask > 0 && ask < 1; }

export function earlyMarketProb(row) {
  const bidUp = num(row.bid_up), askUp = num(row.ask_up), bidDown = num(row.bid_down), askDown = num(row.ask_down);
  if (bidUp != null && askUp != null && openAsk(askUp) && bidUp > 0 && bidUp < 1) return clip((bidUp + askUp) / 2, 0.01, 0.99);
  if (openAsk(askUp) && openAsk(askDown) && askUp + askDown > 0) return clip(askUp / (askUp + askDown), 0.01, 0.99);
  if (openAsk(askUp)) return clip(askUp, 0.01, 0.99);
  if (bidDown != null && askDown != null && openAsk(askDown) && bidDown > 0 && bidDown < 1) return clip(1 - (bidDown + askDown) / 2, 0.01, 0.99);
  return null;
}

function secondsLeft(row) {
  const start = num(row.window_start);
  if (start == null || !row.recorded_at) return 150;
  const stamp = Date.parse(row.recorded_at);
  if (!Number.isFinite(stamp)) return 150;
  return clip(start + 300 - stamp / 1000, 0, 300);
}

export function features(row) {
  const market = marketProb(row);
  const pUp = num(row.p_up);
  const spot = num(row.spot);
  const strike = num(row.price_to_beat) ?? num(row.strike);
  let distance = 0;
  if (spot && strike) distance = clip(((spot - strike) / strike) * 100, -5, 5);
  const physics = pUp == null ? 0.5 : clip(pUp, 0.02, 0.98);
  const anchor = market == null ? 0.5 : market;
  return [1, logit(physics) - logit(anchor), distance, secondsLeft(row) / 300];
}

export const LOW_CONFIDENCE = 0.60;
export const NEAR_BEAT_PCT = 0.02;

export function distancePct(row) {
  const spot = num(row.spot ?? row.live_price);
  const beat = num(row.price_to_beat ?? row.strike);
  if (spot != null && beat != null && beat !== 0) return ((spot - beat) / beat) * 100;
  let feats = row.features;
  if (typeof feats === "string") {
    try { feats = JSON.parse(feats); } catch { feats = null; }
  }
  if (Array.isArray(feats) && feats.length === 4) return num(feats[2]);
  return null;
}

export function lowConviction(row) {
  const dist = distancePct(row);
  const near = dist != null && Math.abs(dist) < NEAR_BEAT_PCT;
  const conf = num(row.confidence);
  if (conf != null) return conf < LOW_CONFIDENCE || near;
  const pUp = num(row.p_up);
  if (pUp != null && Math.abs(pUp - 0.5) < 0.10) return true;
  let market = marketProb(row);
  if (market == null) market = num(row.market ?? row.p_market);
  if (market != null && Math.abs(market - 0.5) < 0.10) return true;
  return near;
}

export function blendLowConviction(pUp, market, low) {
  if (!low) return pUp;
  const anchor = market == null ? 0.5 : clip(market, 0.02, 0.98);
  return clip(0.5 * pUp + 0.5 * anchor, 0.02, 0.98);
}

export function blankWeights() { return [0, 0, 0, 0]; }
export function shrink(seen) { return seen / (seen + SHRINK_PRIOR); }

export function predict(weights, feats, market, seen) {
  const anchor = market == null ? 0.5 : clip(market, 0.02, 0.98);
  let residual = 0;
  for (let i = 0; i < weights.length; i++) residual += weights[i] * feats[i];
  return clip(sigmoid(logit(anchor) + shrink(seen) * residual), 0.02, 0.98);
}

export function adjustAfterResult(weights, feats, market, outcomeUp, seen, verdict) {
  if (verdict === "luck" || String(verdict || "").startsWith("abstain")) return weights.slice();
  const updated = update(weights, feats, market, outcomeUp, seen);
  if (verdict !== "loss") return updated;
  return update(updated, feats, market, outcomeUp, seen + 1);
}

export function update(weights, feats, market, outcomeUp, seen) {
  const p = predict(weights, feats, market, seen);
  const error = p - outcomeUp;
  const rate = 0.06 / (1 + seen / 80);
  return weights.map((weight, i) => {
    const faded = weight * FORGET;
    const step = clip(rate * (error * feats[i] + L2 * faded), -MAX_STEP, MAX_STEP);
    return faded - step;
  });
}

export function edgeMin(seen) {
  const progress = Math.min(Math.max(seen, 0), TARGET_WINDOWS) / TARGET_WINDOWS;
  return 0.04 + 0.06 * (1 - progress);
}

export function sideIfEdge(pUp, askUp, askDown, seen) {
  if (pUp == null) return null;
  const need = edgeMin(seen);
  const costUp = usableAsk(askUp) ? feeCost(askUp) : null;
  const costDown = usableAsk(askDown) ? feeCost(askDown) : null;
  const edgeUp = costUp == null ? null : pUp - costUp;
  const edgeDown = costDown == null ? null : (1 - pUp) - costDown;
  if (edgeUp != null && edgeUp >= need && (edgeDown == null || edgeUp >= edgeDown)) return "UP";
  if (edgeDown != null && edgeDown >= need) return "DOWN";
  return null;
}

function betPnl(side, outcome, askUp, askDown) {
  const ask = side === "UP" ? askUp : askDown;
  if (!usableAsk(ask)) return null;
  const cost = feeCost(ask);
  if (cost == null) return null;
  return side === outcome ? 1 - cost : -cost;
}

function wilson(hits, n, z = 1.96) {
  if (n <= 0) return [null, null];
  const ph = hits / n;
  const den = 1 + z * z / n;
  const centre = (ph + z * z / (2 * n)) / den;
  const margin = z * Math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den;
  return [Math.max(0, centre - margin), Math.min(1, centre + margin)];
}

function meanCi(values, z = 1.96) {
  const n = values.length;
  if (!n) return [null, null, null];
  const mean = values.reduce((a, b) => a + b, 0) / n;
  if (n < 2) return [mean, null, null];
  const variance = values.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1);
  const se = Math.sqrt(variance / n);
  return [mean, mean - z * se, mean + z * se];
}

export function evaluate(forecasts) {
  const learned = forecasts.filter((row) => (row.outcome === "UP" || row.outcome === "DOWN") && row.p_learned != null);
  let hits = 0, brier = 0, marketBrier = 0, marketN = 0, modelHits = 0;
  const modelPnls = [], marketPnls = [], breakEvens = [];
  const buckets = {};
  learned.forEach((row, index) => {
    const outcomeUp = row.outcome === "UP" ? 1 : 0;
    const p = Number(row.p_learned);
    brier += (p - outcomeUp) ** 2;
    if ((p >= 0.5 && row.outcome === "UP") || (p < 0.5 && row.outcome === "DOWN")) hits += 1;
    const edge = Math.min(9, Math.max(0, Math.floor(p * 10)));
    const label = `${edge * 10}-${edge * 10 + 10}%`;
    buckets[label] ??= { n: 0, predicted: 0, up: 0 };
    buckets[label].n += 1;
    buckets[label].predicted += p;
    buckets[label].up += outcomeUp;
    const market = num(row.p_market);
    if (market != null) { marketBrier += (market - outcomeUp) ** 2; marketN += 1; }
    const askUp = num(row.ask_up), askDown = num(row.ask_down);
    const shadow = row.shadow_side;
    let modelSide = null;
    if (shadow === "UP" || shadow === "DOWN") modelSide = shadow;
    else if (shadow !== "ABSTENERSE") {
      const locked = row.decision;
      if (locked === "UP" || locked === "DOWN") modelSide = locked;
      else modelSide = sideIfEdge(p, askUp, askDown, index);
    }
    if (modelSide) {
      const pnl = betPnl(modelSide, row.outcome, askUp, askDown);
      if (pnl != null) {
        modelPnls.push(pnl);
        modelHits += modelSide === row.outcome ? 1 : 0;
        const cost = feeCost(modelSide === "UP" ? askUp : askDown);
        if (cost != null) breakEvens.push(cost);
      }
    }
    const marketSide = sideIfEdge(market, askUp, askDown, index);
    if (marketSide) {
      const pnl = betPnl(marketSide, row.outcome, askUp, askDown);
      if (pnl != null) marketPnls.push(pnl);
    }
  });
  const n = learned.length;
  const recent = learned.slice(-RECENT);
  const recentHits = recent.filter((row) => (Number(row.p_learned) >= 0.5 ? "UP" : "DOWN") === row.outcome).length;
  const recN = modelPnls.length;
  const [hitLow, hitHigh] = wilson(modelHits, recN);
  const [pnlMean, pnlLow, pnlHigh] = meanCi(modelPnls);
  const [marketMean, marketLow, marketHigh] = meanCi(marketPnls);
  const modelBrier = n ? brier / n : null;
  const mktBrier = marketN ? marketBrier / marketN : null;
  const breakEven = breakEvens.length ? breakEvens.reduce((a, b) => a + b, 0) / breakEvens.length : null;
  const reasons = [];
  if (n < MIN_WINDOWS) reasons.push(`Hacen falta ${MIN_WINDOWS} ventanas aprendidas antes de recomendar; hay ${n}.`);
  if (n < TARGET_WINDOWS) reasons.push(`El veredicto sólido pide unas ${TARGET_WINDOWS} ventanas; hay ${n}.`);
  if (recN < MIN_BETS) reasons.push(`Hacen falta ${MIN_BETS} recomendaciones resueltas; hay ${recN}.`);
  if (pnlLow == null || pnlLow <= 0) reasons.push("El intervalo del P&L tras comisión todavía incluye el cero o es negativo.");
  if (hitLow == null || breakEven == null || hitLow <= breakEven) reasons.push("El intervalo del acierto en recomendadas no supera el coste medio tras comisión.");
  if (modelBrier == null || mktBrier == null || modelBrier > mktBrier) reasons.push("El Brier del modelo no mejora al del mercado.");
  const gateOpen = n >= TARGET_WINDOWS && recN >= MIN_BETS && pnlLow != null && pnlLow > 0 && hitLow != null && breakEven != null && hitLow > breakEven && modelBrier != null && mktBrier != null && modelBrier <= mktBrier;
  const calibration = [];
  for (let i = 0; i < 10; i++) {
    const label = `${i * 10}-${i * 10 + 10}%`;
    const bucket = buckets[label];
    calibration.push(bucket
      ? { bucket: label, n: bucket.n, meanPredicted: bucket.predicted / bucket.n, observedUp: bucket.up / bucket.n }
      : { bucket: label, n: 0, meanPredicted: null, observedUp: null });
  }
  return {
    modelName: MODEL_NAME,
    windowsLearned: n,
    targetWindows: TARGET_WINDOWS,
    recentN: recent.length,
    recentHitRate: recent.length ? recentHits / recent.length : null,
    hitRate: n ? hits / n : null,
    brier: modelBrier,
    marketBrier: mktBrier,
    recommendedN: recN,
    recommendedHits: modelHits,
    recommendedHitRate: recN ? modelHits / recN : null,
    recommendedHitLow: hitLow,
    recommendedHitHigh: hitHigh,
    coverage: n ? recN / n : null,
    paperBets: recN,
    pnlAfterFees: modelPnls.length ? modelPnls.reduce((a, b) => a + b, 0) : null,
    pnlMean, pnlLow, pnlHigh,
    marketBets: marketPnls.length,
    marketPnlAfterFees: marketPnls.length ? marketPnls.reduce((a, b) => a + b, 0) : null,
    marketPnlMean: marketMean, marketPnlLow: marketLow, marketPnlHigh: marketHigh,
    edgeMin: edgeMin(n),
    calibration,
    gateOpen,
    solidVerdict: gateOpen,
    gateReasons: reasons,
    threshold: {
      minWindows: MIN_WINDOWS,
      targetWindows: TARGET_WINDOWS,
      minBets: MIN_BETS,
      edgeNow: edgeMin(n),
      note: "ABSTENERSE hasta unas 3000 ventanas, con intervalo de acierto y de P&L tras comisión por encima del mercado. El margen exigido baja de 10 a 4 puntos al crecer la muestra.",
    },
  };
}

export function parseWeights(raw) {
  try {
    const data = typeof raw === "string" ? JSON.parse(raw) : raw;
    if (!Array.isArray(data) || data.length !== 4) return blankWeights();
    return data.map((value) => num(value) ?? 0);
  } catch {
    return blankWeights();
  }
}
