/** Aprendizaje cada 5 ventanas cerradas, con holdout y versiones. */

import { readFile } from "node:fs/promises";
import { adjustAfterResult, features, feeCost, marketProb, predict, update } from "./learn.mjs";

export const BATCH = 5;
export const RECENT_HOLDOUT = 5;

function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export async function loadHoldout() {
  try {
    const payload = JSON.parse(await readFile(new URL("../model/holdout.json", import.meta.url), "utf8"));
    const rows = Array.isArray(payload?.rows) ? payload.rows : [];
    return rows.flatMap((row) => {
      const feats = row.x || row.features;
      const outcome = row.o || row.outcome;
      if ((outcome !== "UP" && outcome !== "DOWN") || !Array.isArray(feats) || feats.length !== 4) return [];
      const fill = num(row.f ?? row.fillUp);
      return [{
        window_start: row.w ?? row.window_start,
        outcome,
        features: feats.map(Number),
        market: num(row.m ?? row.market),
        p_up: num(row.p ?? row.p_up),
        ask_up: fill,
        ask_down: fill == null ? null : 1 - fill,
        decision: null,
        missed: 0,
      }];
    });
  } catch {
    return [];
  }
}

function rowFeatures(row) {
  let raw = row.features;
  if (typeof raw === "string") {
    try { raw = JSON.parse(raw); } catch { raw = null; }
  }
  if (Array.isArray(raw) && raw.length === 4) return raw.map(Number);
  if (row.p_up == null && row.spot == null) return null;
  try { return features(row); } catch { return null; }
}

function rowMarket(row) {
  if (row.market != null) return num(row.market);
  if (row.p_market != null) return num(row.p_market);
  return marketProb(row);
}

export function canScore(row) {
  return (row.outcome === "UP" || row.outcome === "DOWN") && rowFeatures(row) != null;
}

export function scoreModel(weights, seen, rows) {
  let hits = 0;
  let n = 0;
  let pnl = 0;
  let pnlN = 0;
  for (const row of rows) {
    if (!canScore(row)) continue;
    const pUp = predict(weights, rowFeatures(row), rowMarket(row), seen);
    const side = pUp >= 0.5 ? "UP" : "DOWN";
    n += 1;
    if (side === row.outcome) hits += 1;
    const ask = num(side === "UP" ? row.ask_up : row.ask_down);
    const cost = feeCost(ask);
    if (cost == null) continue;
    pnlN += 1;
    pnl += side === row.outcome ? 1 - cost : -cost;
  }
  return {
    n,
    hits,
    hitRate: n ? hits / n : null,
    pnl: pnlN ? pnl : null,
    pnlN,
    pnlMean: pnlN ? pnl / pnlN : null,
  };
}

function publicScore(rows) {
  let hits = 0;
  let decided = 0;
  let misses = 0;
  let pnl = 0;
  let pnlN = 0;
  for (const row of rows) {
    const decision = row.decision;
    const outcome = row.outcome;
    if ((decision !== "UP" && decision !== "DOWN") || (outcome !== "UP" && outcome !== "DOWN")) {
      if (outcome === "UP" || outcome === "DOWN") misses += 1;
      continue;
    }
    decided += 1;
    if (decision === outcome) hits += 1;
    else misses += 1;
    const cost = feeCost(num(decision === "UP" ? row.ask_up : row.ask_down));
    if (cost == null) continue;
    pnlN += 1;
    pnl += decision === outcome ? 1 - cost : -cost;
  }
  return { decided, hits, misses, hitRate: decided ? hits / decided : null, pnl: pnlN ? pnl : null, pnlN };
}

function fit(weights, seen, rows) {
  let next = weights.slice();
  let count = Number(seen) || 0;
  let used = 0;
  for (const row of rows) {
    if (!canScore(row)) continue;
    const feats = rowFeatures(row);
    const market = rowMarket(row);
    const outcomeUp = row.outcome === "UP" ? 1 : 0;
    next = update(next, feats, market, outcomeUp, count);
    count += 1;
    const side = row.decision === "UP" || row.decision === "DOWN" ? row.decision : "ABSTENERSE";
    let verdict = row.verdict;
    if (!verdict) verdict = side === "UP" || side === "DOWN" ? (side === row.outcome ? "win" : "loss") : "abstain-miss";
    next = adjustAfterResult(next, feats, market, outcomeUp, count, String(verdict));
    used += 1;
  }
  return { weights: next, seen: count, used };
}

function notWorse(candidate, current, label) {
  if (!current.n || !candidate.n) return [false, `${label}: sin ventanas medibles`];
  if (candidate.hitRate + 1e-12 < current.hitRate) {
    return [false, `${label}: acierto ${candidate.hitRate.toFixed(4)} peor que ${current.hitRate.toFixed(4)}`];
  }
  if (!current.pnlN || !candidate.pnlN) {
    return [false, `${label}: P&L tras $0.01 sin muestra comparable`];
  }
  if (candidate.pnl + 1e-9 < current.pnl) {
    return [false, `${label}: P&L ${candidate.pnl.toFixed(4)} peor que ${current.pnl.toFixed(4)}`];
  }
  return [true, `${label}: igual o mejor`];
}

export function analyze(rows, weights) {
  const hits = [];
  const misses = [];
  const names = ["sesgo", "fisica-menos-mercado", "distancia", "tiempo-restante"];
  for (const row of rows) {
    if (row.outcome !== "UP" && row.outcome !== "DOWN") continue;
    const decision = row.decision === "UP" || row.decision === "DOWN" ? row.decision : null;
    const feats = rowFeatures(row);
    const item = { window: row.window_start, decision: decision || "sin decisión", outcome: row.outcome };
    if (!decision) {
      item.why = "La ventana cerró sin decisión bloqueada.";
      misses.push(item);
      continue;
    }
    if (decision === row.outcome) {
      item.why = row.why || `Acierto ${decision}.`;
      hits.push(item);
      continue;
    }
    let why = row.why;
    if (!why && feats) {
      const parts = names.map((name, i) => ({ name, value: weights[i] * feats[i] }));
      parts.sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
      const lead = parts.slice(0, 2).map((part) => `${part.name} ${part.value >= 0 ? "+" : ""}${part.value.toFixed(3)}`).join(", ");
      why = `Falló ${decision} y salió ${row.outcome}. Lo que más empujó: ${lead}.`;
    }
    item.why = why || `Falló ${decision} y salió ${row.outcome}.`;
    misses.push(item);
  }
  return {
    hits: hits.length,
    misses: misses.length,
    missNotes: misses.slice(0, 8).map((item) => item.why),
    hitNotes: hits.slice(0, 4).map((item) => item.why),
  };
}

export function runCycle({ weights, seen, liveRows, holdoutRows, first = false }) {
  const closed = liveRows.filter((row) => row.outcome === "UP" || row.outcome === "DOWN")
    .sort((a, b) => Number(a.window_start || 0) - Number(b.window_start || 0));
  const analysis = analyze(closed, weights);
  const scored = closed.filter(canScore);
  const holdout = holdoutRows || [];
  const recent = scored.length >= RECENT_HOLDOUT ? scored.slice(-RECENT_HOLDOUT) : [];
  const recentIds = new Set(recent.map((row) => row.window_start));
  const train = scored.filter((row) => !recentIds.has(row.window_start));
  const currentRecent = scoreModel(weights, seen, recent);
  const currentHist = scoreModel(weights, seen, holdout);
  const fitted = fit(weights, seen, train);
  const candidateRecent = scoreModel(fitted.weights, fitted.seen, recent);
  const candidateHist = scoreModel(fitted.weights, fitted.seen, holdout);
  const reasons = [];
  let accepted = true;
  if (closed.length < BATCH && !first) {
    accepted = false;
    reasons.push("todavía no hay 5 ventanas cerradas nuevas");
  }
  if (!recent.length) {
    accepted = false;
    reasons.push("holdout reciente insuficiente");
  }
  if (!holdout.length) {
    accepted = false;
    reasons.push("holdout histórico no disponible");
  }
  if (accepted) {
    const [okRecent, whyRecent] = notWorse(candidateRecent, currentRecent, "holdout reciente");
    const [okHist, whyHist] = notWorse(candidateHist, currentHist, "holdout histórico");
    reasons.push(whyRecent, whyHist);
    accepted = okRecent && okHist;
  }
  if (fitted.used === 0) {
    accepted = false;
    reasons.push("ninguna ventana del lote tenía rasgos para aprender");
  }
  return {
    at: new Date().toISOString().replace(/\.\d{3}Z$/, "+00:00"),
    first,
    windowsAnalyzed: closed.length,
    trainable: scored.length,
    trained: accepted ? fitted.used : 0,
    accepted,
    reason: reasons.join("; ") || "sin comparación",
    public: publicScore(closed),
    analysis,
    recent: { current: currentRecent, candidate: candidateRecent, n: recent.length },
    historical: { current: currentHist, candidate: candidateHist, n: holdout.length },
    weights: accepted ? fitted.weights : weights.slice(),
    seen: accepted ? fitted.seen : Number(seen) || 0,
    candidateWeights: fitted.weights,
    candidateSeen: fitted.seen,
    previousWeights: weights.slice(),
    previousSeen: Number(seen) || 0,
  };
}

export function cycleLine(cycle) {
  if (!cycle) return "Último ciclo: todavía no hay un ciclo de aprendizaje.";
  const verdict = cycle.accepted ? "aceptado" : "rechazado";
  return `Último ciclo: ${cycle.at || "sin fecha"} · ${cycle.windowsAnalyzed || 0} ventanas · ${verdict} · ${cycle.reason || "sin motivo"}`;
}
