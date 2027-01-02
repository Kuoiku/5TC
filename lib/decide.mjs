/** One locked decision per window. Mirrors decide.py. */

export const DEADLINE_S = 180;
export const WINDOW_S = 300;
export const DEFAULT_COMMIT_S = 180;
export const WAIT = "WAIT";
const BUCKETS = Array.from({ length: 8 }, (_, i) => 180 + i * 15);

export function publicSide(side) {
  return side === "UP" || side === "DOWN" ? side : WAIT;
}
const MIN_TIMING_WINDOWS = 8;
const FEATURE_NAMES = ["sesgo", "fisica-menos-mercado", "distancia", "tiempo-restante"];

export function pagePrice(value) {
  if (value == null || !Number.isFinite(Number(value))) return null;
  return "$" + Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function pricesMatch(left, right) {
  if (left == null || right == null) return false;
  return pagePrice(left) === pagePrice(right);
}

export function commitSecond(raw) {
  const second = Number(raw);
  if (!Number.isFinite(second)) return DEFAULT_COMMIT_S;
  return Math.max(DEADLINE_S, Math.min(WINDOW_S - 1, Math.trunc(second)));
}

export function shouldLock(elapsed, chosen, ready) {
  void chosen;
  void ready;
  return elapsed >= DEADLINE_S && elapsed < WINDOW_S;
}

function finite(value) {
  if (value == null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export function publicModelDecision(pLearned, pMarket, pPhysics, live, beat) {
  const liveN = finite(live);
  const beatN = finite(beat);
  const marketN = finite(pMarket);
  const physicsN = finite(pPhysics);
  const learnedN = finite(pLearned);
  if (liveN == null && beatN == null && marketN == null && physicsN == null && learnedN == null) return { side: null, confidence: null };
  let probability = physicsN ?? learnedN ?? marketN;
  if (probability == null && liveN != null && beatN != null) probability = liveN >= beatN ? 0.5 : 0.499999;
  if (probability == null) return { side: null, confidence: null };
  const side = probability >= 0.5 ? "UP" : "DOWN";
  return { side, confidence: confidenceOf(probability, side) };
}

export function confidenceOf(pUp, side) {
  if (pUp == null || !Number.isFinite(pUp)) return null;
  if (side === "UP") return pUp;
  if (side === "DOWN") return 1 - pUp;
  return Math.max(pUp, 1 - pUp);
}

export function lockedPnl(side, outcome, askUp, askDown, feeCost) {
  if (side !== "UP" && side !== "DOWN") return 0;
  const ask = side === "UP" ? askUp : askDown;
  if (ask == null || ask < 0.05 || ask > 0.95) return null;
  const cost = feeCost(ask);
  if (cost == null) return null;
  return side === outcome ? 1 - cost : -cost;
}

function tickNear(ticks, bucket) {
  let best = null;
  let bestGap = 8;
  for (const tick of ticks) {
    const elapsed = Number(tick.elapsed);
    if (!Number.isFinite(elapsed)) continue;
    const gap = Math.abs(elapsed - bucket);
    if (gap <= bestGap) {
      best = tick;
      bestGap = gap;
    }
  }
  return best;
}

export function chooseTiming(samples) {
  const scores = Object.fromEntries(BUCKETS.map((bucket) => [bucket, []]));
  for (const sample of samples) {
    if (sample.outcome !== "UP" && sample.outcome !== "DOWN") continue;
    for (const bucket of BUCKETS) {
      const tick = tickNear(sample.ticks || [], bucket);
      if (!tick) continue;
      const side = tick.shadow || tick.side || "ABSTENERSE";
      if (side !== "UP" && side !== "DOWN") continue;
      const pnl = tick.pnl == null ? null : Number(tick.pnl);
      if (pnl == null || !Number.isFinite(pnl)) continue;
      scores[bucket].push(pnl);
    }
  }
  const ranked = [];
  for (const bucket of BUCKETS) {
    const values = scores[bucket];
    if (values.length < MIN_TIMING_WINDOWS) continue;
    ranked.push({ mean: values.reduce((a, b) => a + b, 0) / values.length, n: values.length, bucket });
  }
  if (!ranked.length) {
    return {
      commitSecond: DEFAULT_COMMIT_S,
      samples: 0,
      reason: "Todavía no hay suficientes apuestas en papel con ticks para cambiar el segundo de decisión. No se decide antes de 180 s.",
    };
  }
  ranked.sort((a, b) => b.mean - a.mean || b.n - a.n || a.bucket - b.bucket);
  const best = ranked[0];
  return {
    commitSecond: best.bucket,
    samples: best.n,
    meanPnl: best.mean,
    reason: `Con ${best.n} ventanas resueltas, el segundo ${best.bucket} tuvo el mejor P&L medio tras comisión (${best.mean.toFixed(3)}).`,
  };
}

export function contributions(weights, feats) {
  const rows = FEATURE_NAMES.map((name, i) => ({
    name,
    weight: weights[i],
    feature: feats[i],
    contribution: weights[i] * feats[i],
  }));
  rows.sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
  return rows;
}

export function postmortem(input) {
  const parts = contributions(input.weights, input.feats);
  const predictedUp = input.pUp == null ? null : input.pUp >= 0.5;
  const outcomeUp = input.outcome === "UP";
  const directionHit = predictedUp != null && predictedUp === outcomeUp;
  const acted = input.side === "UP" || input.side === "DOWN";
  const won = acted && input.side === input.outcome;
  const lost = acted && input.side !== input.outcome;
  const drivers = parts.filter((row) => Math.abs(row.contribution) >= 0.01).slice(0, 3);
  const shown = drivers.length ? drivers : parts.slice(0, 2);
  const misleading = [];
  const helpful = [];
  for (const row of parts) {
    if (Math.abs(row.contribution) < 0.005) continue;
    if ((row.contribution > 0) === outcomeUp) helpful.push(row.name);
    else misleading.push(row.name);
  }
  const marketSide = input.pMarket == null ? null : (input.pMarket >= 0.5 ? "UP" : "DOWN");
  const luck = Boolean(won && marketSide === input.outcome && !directionHit);
  let why;
  let verdict;
  if (lost) {
    verdict = "loss";
    why = "Perdió. Las señales que empujaron al lado equivocado fueron: " + (misleading.join(", ") || "ninguna con peso claro") + ". Esas señales quedan penalizadas para no repetir el mismo patrón.";
  } else if (won && luck) {
    verdict = "luck";
    why = "Ganó, pero el residuo del modelo no apuntaba al resultado y el mercado sí. Se trata como suerte: no se refuerzan esas señales.";
  } else if (won) {
    verdict = "win";
    why = "Ganó. Las señales que sí empujaron al resultado fueron: " + (helpful.join(", ") || "el ancla del mercado") + ". Esas señales se refuerzan.";
  } else if (input.side === "ABSTENERSE") {
    verdict = directionHit ? "abstain-hit" : "abstain-miss";
    why = "ABSTENERSE. El resultado fue " + input.outcome + ". No hay P&L de una apuesta. " + (directionHit ? "La dirección del modelo habría acertado." : "La dirección del modelo no habría acertado.");
  } else {
    verdict = "unknown";
    why = "Sin resultado comparable.";
  }
  const driverText = shown.map((row) => `${row.name} ${row.contribution >= 0 ? "+" : ""}${row.contribution.toFixed(3)}`).join(", ");
  return {
    side: input.side,
    outcome: input.outcome,
    verdict,
    directionHit,
    confidence: input.confidence,
    pUp: input.pUp,
    pMarket: input.pMarket,
    decisionAt: input.decisionAt,
    elapsed: input.elapsed,
    priceToBeat: input.priceToBeat,
    livePrice: input.livePrice,
    finalPrice: input.finalPrice,
    askUp: input.askUp,
    askDown: input.askDown,
    pnl: input.pnl,
    contributions: parts,
    misleading,
    helpful,
    luck,
    why: why + " Señales en el momento de la decisión: " + driverText + ".",
  };
}

export function lessons(postmortems) {
  const groups = {};
  const add = (label, failed) => {
    groups[label] ??= { n: 0, fails: 0 };
    groups[label].n += 1;
    groups[label].fails += failed ? 1 : 0;
  };
  for (const row of postmortems) {
    const failed = row.verdict === "loss" || row.verdict === "abstain-miss";
    if (Number.isFinite(row.elapsed)) {
      if (row.elapsed < 60) add("decidió antes de 60 s", failed);
      else if (row.elapsed < 120) add("decidió entre 60 y 120 s", failed);
      else add("decidió entre 120 y 180 s", failed);
    }
    if (Number.isFinite(row.priceToBeat) && Number.isFinite(row.livePrice) && row.priceToBeat) {
      const gap = Math.abs(row.livePrice - row.priceToBeat) / row.priceToBeat;
      add(gap < 0.0004 ? "precio muy cerca de la barrera" : "precio separado de la barrera", failed);
    }
    if (row.askUp != null && row.askDown != null) {
      const spread = Math.abs(row.askUp + row.askDown - 1);
      add(spread > 0.04 ? "libro ancho" : "libro estrecho", failed);
    }
    add(row.side === "ABSTENERSE" ? "se abstuvo" : "recomendó un lado", failed);
  }
  return Object.entries(groups)
    .filter(([, bucket]) => bucket.n >= 3)
    .map(([condition, bucket]) => ({ condition, n: bucket.n, failRate: bucket.fails / bucket.n, fails: bucket.fails }))
    .sort((a, b) => b.failRate - a.failRate || b.n - a.n)
    .slice(0, 8);
}
