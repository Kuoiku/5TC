import { createHash, timingSafeEqual } from "node:crypto";
import { sql } from "./db.mjs";
import { notifyMilestones } from "./milestones.mjs";
import { getIdentity, requireIdentity } from "../cursor/identity.js";

const VERSION = "1.07";
const cache = globalThis;
cache.desk ??= {
  memory: new Map(),
  inflight: new Map(),
  twap: [],
  gdeltUntil: 0,
  gdeltWait: 60,
  macroUntil: 0,
  comments: new Map(),
};

function nowIso() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "+00:00");
}

function asFloat(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function parseArray(value) {
  if (Array.isArray(value)) return value;
  if (typeof value === "string") {
    try {
      const parsed = JSON.parse(value);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }
  return [];
}

async function httpJson(url, timeoutMs = 9000) {
  const response = await fetch(url, {
    headers: { "User-Agent": "5TC-BTC-Decision-Desk/1.07", Accept: "application/json" },
    signal: AbortSignal.timeout(timeoutMs),
    cache: "no-store",
  });
  if (!response.ok) {
    const error = new Error("HTTP " + response.status);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function cached(key, ttlMs, loader, staleMs = 0) {
  const hit = cache.desk.memory.get(key);
  if (hit && Date.now() - hit.at < ttlMs) return Promise.resolve(hit.value);
  if (cache.desk.inflight.has(key)) return cache.desk.inflight.get(key);
  const pending = (async () => {
    try {
      const value = await loader();
      cache.desk.memory.set(key, { at: Date.now(), value });
      return value;
    } catch (error) {
      const stale = cache.desk.memory.get(key);
      if (stale && staleMs && Date.now() - stale.at < staleMs) {
        return stale.value && typeof stale.value === "object" ? { ...stale.value, stale: true } : stale.value;
      }
      throw error;
    } finally {
      cache.desk.inflight.delete(key);
    }
  })();
  cache.desk.inflight.set(key, pending);
  return pending;
}

function quoteFromBook(data) {
  const best = (levels, pickMax) => {
    const parsed = [];
    for (const level of levels || []) {
      const price = asFloat(level?.price);
      const size = asFloat(level?.size ?? level?.quantity);
      if (price == null || price <= 0) continue;
      parsed.push([price, size == null || size < 0 ? 0 : size]);
    }
    if (!parsed.length) return [null, null];
    parsed.sort((a, b) => (pickMax ? b[0] - a[0] : a[0] - b[0]));
    return parsed[0];
  };
  const [bid, bidSize] = best(data?.bids, true);
  const [ask, askSize] = best(data?.asks, false);
  return { bid, bidSize, ask, askSize };
}

function feeCost(ask) {
  if (ask == null || ask < 0 || ask > 1) return null;
  return ask + 0.05 * ask * (1 - ask);
}

function normCdf(z) {
  const t = 1 / (1 + 0.2316419 * Math.abs(z));
  const d = 0.3989423 * Math.exp((-z * z) / 2);
  const p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
  return z > 0 ? 1 - p : p;
}

function probUp(price, strike, sigma1m, secsLeft, avgSoFar) {
  if (![price, strike, sigma1m, secsLeft].every(Number.isFinite)) return null;
  if (price <= 0 || strike <= 0 || sigma1m < 0 || secsLeft < 0 || secsLeft > 300) return null;
  const avg = avgSoFar == null ? price : avgSoFar;
  const s = (0.94 * sigma1m) / Math.sqrt(60);
  let mean = price;
  let sd;
  if (secsLeft >= 60) sd = s * Math.sqrt(Math.max(0, secsLeft - 40));
  else {
    mean = (avg * (60 - secsLeft) + price * secsLeft) / 60;
    sd = s * Math.sqrt(secsLeft ** 3 / 10800);
  }
  return normCdf((mean - strike) / Math.max(sd, 1e-9));
}

async function gammaEvents(slug) {
  const url = "https://gamma-api.polymarket.com/events?" + new URLSearchParams({ slug, _: String(Date.now()) });
  const payload = await httpJson(url, 8000);
  return Array.isArray(payload) ? payload : [];
}

async function officialWindow(start) {
  return cached("official:" + start, 10000, async () => {
    const events = await gammaEvents("btc-updown-5m-" + start);
    const meta = events[0]?.eventMetadata && typeof events[0].eventMetadata === "object" ? events[0].eventMetadata : {};
    let beat = asFloat(meta.priceToBeat);
    const final = asFloat(meta.finalPrice);
    let source = beat != null ? "gamma-priceToBeat" : null;
    if (beat == null) {
      const previous = await gammaEvents("btc-updown-5m-" + (start - 300));
      const prevFinal = asFloat(previous[0]?.eventMetadata?.finalPrice);
      if (prevFinal != null) {
        beat = prevFinal;
        source = "gamma-previous-finalPrice";
      }
    }
    return { priceToBeat: beat, finalPrice: final, source, official: beat != null, retrieved_at: nowIso() };
  }, 20000);
}

async function refreshTwap() {
  if (cache.desk.twapRefresh) return cache.desk.twapRefresh;
  cache.desk.twapRefresh = (async () => {
    const have = cache.desk.twap.length >= 30;
    const limit = have ? 120 : 1000;
    const raw = await httpJson("https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1s&limit=" + limit, 8000);
    const samples = [];
    if (Array.isArray(raw)) {
      for (const row of raw) {
        const stamp = Math.floor(Number(row[0]) / 1000);
        const price = Number(row[4]);
        if (Number.isFinite(stamp) && Number.isFinite(price)) samples.push([stamp, price]);
      }
    }
    if (samples.length < 30 && !have) throw new Error("Muestra TWAP insuficiente");
    if (!samples.length) throw new Error("Muestra TWAP insuficiente");
    if (!have) {
      cache.desk.twap = samples;
      return;
    }
    const merged = new Map(cache.desk.twap);
    for (const [stamp, price] of samples) merged.set(stamp, price);
    cache.desk.twap = [...merged.entries()].sort((a, b) => a[0] - b[0]).slice(-1200);
  })().finally(() => { cache.desk.twapRefresh = null; });
  return cache.desk.twapRefresh;
}

function twapAt(ts, window = 60) {
  const vals = cache.desk.twap.filter(([stamp]) => ts - window < stamp && stamp <= ts).map(([, price]) => price);
  if (vals.length < Math.max(8, Math.floor(window / 6))) return null;
  return vals.reduce((a, b) => a + b, 0) / vals.length;
}

function sigma1m() {
  const byMin = new Map();
  for (const [stamp, price] of cache.desk.twap) byMin.set(Math.floor(stamp / 60), price);
  const closes = [...byMin.keys()].sort((a, b) => a - b).map((k) => byMin.get(k));
  if (closes.length < 8) return null;
  const diffs = closes.slice(1).map((price, i) => price - closes[i]);
  const mean = diffs.reduce((a, b) => a + b, 0) / diffs.length;
  const variance = diffs.reduce((a, b) => a + (b - mean) ** 2, 0) / (diffs.length - 1);
  return Math.sqrt(variance);
}

async function estimatedBarrier() {
  const last = cache.desk.twap.at(-1)?.[0] || 0;
  const age = Date.now() / 1000 - last;
  if (!last || age > 12) {
    try { await refreshTwap(); } catch { /* keep previous samples */ }
  } else if (age > 4) {
    refreshTwap().catch(() => {});
  }
  const now = Math.floor(Date.now() / 1000);
  const start = now - (now % 300);
  const secsLeft = Math.max(0, start + 300 - now);
  const strike = twapAt(start);
  const twapNow = twapAt(now);
  const spot = cache.desk.twap.at(-1)?.[1] ?? null;
  const closing = secsLeft < 60 ? cache.desk.twap.filter(([stamp]) => start + 240 < stamp && stamp <= now).map(([, price]) => price) : [];
  const avgSoFar = closing.length ? closing.reduce((a, b) => a + b, 0) / closing.length : spot;
  return {
    official: false,
    source: "binance-1s-estimated",
    windowStart: start,
    secondsLeft: secsLeft,
    strike,
    strikeReady: strike != null,
    twapNow,
    spot,
    avgSoFar,
    sigma1m: sigma1m(),
    sampleAt: cache.desk.twap.at(-1)?.[0] ?? null,
    retrieved_at: nowIso(),
  };
}

export async function barrierSnapshot() {
  const stamp = Math.floor(Date.now() / 1000);
  const start = stamp - (stamp % 300);
  const officialPromise = officialWindow(start).catch(() => ({ priceToBeat: null, finalPrice: null, source: null, official: false }));
  const estimated = await estimatedBarrier();
  let official = { priceToBeat: null, finalPrice: null, source: null, official: false };
  try { official = await officialPromise; } catch { /* fallback below */ }
  const strike = official.official ? official.priceToBeat : estimated.strike;
  const price = estimated.twapNow ?? estimated.spot;
  const pUp = price && strike && estimated.sigma1m != null ? probUp(price, strike, estimated.sigma1m, estimated.secondsLeft, estimated.avgSoFar) : null;
  const officialOk = Boolean(official.official && strike != null);
  return {
    ...estimated,
    official: officialOk,
    officialStrike: officialOk,
    currentPriceOfficial: false,
    source: officialOk ? official.source : "binance-1s-estimated",
    label: officialOk
      ? "Barrera oficial: TWAP Chainlink publicado por Polymarket en Gamma. El precio actual sigue siendo una estimación Binance; el stream Chainlink en vivo exige credenciales."
      : "Barrera de respaldo: TWAP 60s estimado con velas de 1s de Binance. Gamma todavía no publicó el price to beat oficial.",
    strike,
    strikeReady: strike != null,
    estimatedStrike: estimated.strike,
    priceToBeat: official.priceToBeat,
    finalPrice: official.finalPrice,
    pUp,
    distance: price != null && strike != null ? price - strike : null,
    liveChainlink: false,
    liveChainlinkNote: "PolyBolt exige credenciales CLOB y una clave Chainlink. El socket público antiguo ya no entrega precios.",
  };
}

export async function polymarketEvent(slug) {
  if (!/^btc-updown-5m-\d{9,11}$/.test(slug)) {
    const error = new Error("Slug de mercado no válido");
    error.status = 400;
    throw error;
  }
  return cached("polymarket:" + slug, 3000, async () => {
    const payload = await gammaEvents(slug);
    if (!payload.length) return { found: false, slug };
    const event = payload[0];
    const market = (event.markets || [])[0];
    if (!market) return { found: false, slug };
    const outcomes = parseArray(market.outcomes);
    const version = String(market.version || "").toLowerCase();
    let idField = "clobTokenIds";
    if (version === "v2") idField = "positionIds";
    else if (version && version !== "v1") idField = parseArray(market.positionIds).length ? "positionIds" : "clobTokenIds";
    else if (!parseArray(market.clobTokenIds).length) idField = "positionIds";
    const tokens = parseArray(market[idField]);
    const tokenMap = {};
    outcomes.forEach((outcome, i) => { if (tokens[i]) tokenMap[String(outcome).toLowerCase()] = String(tokens[i]); });
    const upToken = tokenMap.up || null;
    const downToken = tokenMap.down || null;
    const bookErrors = [];
    let up = { bid: null, ask: null };
    let down = { bid: null, ask: null };
    if (upToken) {
      try { up = quoteFromBook(await httpJson("https://clob.polymarket.com/book?" + new URLSearchParams({ token_id: upToken }), 8000)); }
      catch (error) { bookErrors.push("UP: " + error.name); }
    } else bookErrors.push("Falta el identificador UP");
    if (downToken) {
      try { down = quoteFromBook(await httpJson("https://clob.polymarket.com/book?" + new URLSearchParams({ token_id: downToken }), 8000)); }
      catch (error) { bookErrors.push("DOWN: " + error.name); }
    } else bookErrors.push("Falta el identificador DOWN");
    const meta = event.eventMetadata && typeof event.eventMetadata === "object" ? event.eventMetadata : {};
    return {
      found: true,
      version: idField === "positionIds" ? "v2" : "v1",
      slug,
      title: String(event.title || market.question || slug).slice(0, 300),
      url: "https://polymarket.com/event/" + String(event.slug || slug),
      upToken,
      downToken,
      up,
      down,
      priceToBeat: asFloat(meta.priceToBeat),
      finalPrice: asFloat(meta.finalPrice),
      liquidity: asFloat(market.liquidity || event.liquidity),
      resolutionSource: String(market.resolutionSource || event.resolutionSource || "").slice(0, 500),
      description: String(market.description || event.description || "").slice(0, 2000),
      endDate: market.endDate || event.endDate || "",
      acceptingOrders: market.acceptingOrders == null ? null : Boolean(market.acceptingOrders),
      bookError: bookErrors.length ? bookErrors.join("; ") : null,
      tickSize: asFloat(market.orderPriceMinTickSize),
      closed: Boolean(market.closed),
      resolutionStatus: String(market.resolutionStatus || "").slice(0, 40),
      outcomePrices: parseArray(market.outcomePrices),
      fees: {
        feesEnabled: typeof market.feesEnabled === "boolean" ? market.feesEnabled : null,
        feeType: String(market.feeType || "").slice(0, 80),
        takerBaseFee: asFloat(market.takerBaseFee),
        makerBaseFee: asFloat(market.makerBaseFee),
        feeSchedule: market.feeSchedule || null,
      },
      retrieved_at: nowIso(),
    };
  }, 20000);
}

function newsFallback() {
  const stale = cache.desk.memory.get("news:bitcoin");
  if (stale && Date.now() - stale.at < 3600000) {
    return { ...stale.value, stale: true, pending: true, note: "GDELT se está actualizando. Se muestra el último resultado válido." };
  }
  return { articles: [], provider: "GDELT DOC 2.0", pending: true, note: "GDELT se está consultando. No se inventan titulares.", retrieved_at: nowIso() };
}

async function gdeltNews() {
  const hit = cache.desk.memory.get("news:bitcoin");
  if (hit && Date.now() - hit.at < 300000) return hit.value;
  if (Date.now() < cache.desk.gdeltUntil) {
    const stale = cache.desk.memory.get("news:bitcoin");
    if (stale) return { ...stale.value, stale: true, backoff: true, note: "GDELT pidió esperar. Se muestra el último resultado válido." };
    return { articles: [], provider: "GDELT DOC 2.0", backoff: true, note: "GDELT está limitando consultas. No se inventan titulares.", retrieved_at: nowIso() };
  }
  if (!cache.desk.newsRefresh) {
    cache.desk.newsRefresh = cached("news:bitcoin", 300000, async () => {
      const params = new URLSearchParams({
        query: '(bitcoin OR BTC OR "bitcoin ETF" OR "crypto regulation")',
        mode: "ArtList",
        format: "json",
        maxrecords: "18",
        sort: "datedesc",
      });
      try {
        const data = await httpJson("https://api.gdeltproject.org/api/v2/doc/doc?" + params, 6000);
        cache.desk.gdeltWait = 60;
        cache.desk.gdeltUntil = 0;
        const articles = [];
        for (const item of data.articles || []) {
          const title = String(item.title || "").trim();
          const url = String(item.url || "").trim();
          if (!title || !/^https?:\/\//.test(url)) continue;
          articles.push({
            title: title.slice(0, 350),
            url: url.slice(0, 1800),
            domain: String(item.domain || "").slice(0, 120),
            seendate: String(item.seendate || "").slice(0, 30),
            sourcecountry: String(item.sourcecountry || "").slice(0, 20),
            language: String(item.language || "").slice(0, 20),
          });
        }
        return { articles, provider: "GDELT DOC 2.0", retrieved_at: nowIso() };
      } catch (error) {
        if (error.status === 429) {
          cache.desk.gdeltWait = Math.min(900, Math.max(60, cache.desk.gdeltWait * 2));
          cache.desk.gdeltUntil = Date.now() + cache.desk.gdeltWait * 1000;
        }
        throw error;
      }
    }, 3600000).catch(() => {
      const stale = cache.desk.memory.get("news:bitcoin");
      if (stale) return stale.value;
      return { articles: [], provider: "GDELT DOC 2.0", note: "GDELT no respondió. No se inventan titulares.", retrieved_at: nowIso() };
    }).finally(() => { cache.desk.newsRefresh = null; });
  }
  return newsFallback();
}

async function macroCalendar() {
  if (Date.now() < cache.desk.macroUntil) {
    const stale = cache.desk.memory.get("macro:usd");
    if (stale) return { ...stale.value, stale: true, backoff: true };
    return { events: [], source: null, empty: true, note: "El calendario está en pausa por límite de consultas. No se inventan eventos.", retrieved_at: nowIso() };
  }
  try {
    return await cached("macro:usd", 600000, async () => {
      const today = new Date();
      const from = new Date(today.getTime() - 86400000).toISOString().slice(0, 10);
      const to = new Date(today.getTime() + 8 * 86400000).toISOString().slice(0, 10);
      const url = "https://xoomar.com/api/markets/calendar?" + new URLSearchParams({ importance: "high,med", from, to });
      let payload;
      try { payload = await httpJson(url, 10000); }
      catch (error) {
        if (error.status === 429) cache.desk.macroUntil = Date.now() + 180000;
        throw error;
      }
      const events = [];
      for (const item of payload.data || []) {
        const name = String(item.eventName || "").trim();
        const when = String(item.scheduledAt || "").trim();
        if (!name || !when) continue;
        events.push({
          name: name.slice(0, 160),
          scheduledAt: when.slice(0, 40),
          importance: String(item.importance || "").slice(0, 12),
          source: String(item.source || "").slice(0, 24),
          previous: item.previous == null || item.previous === "" ? null : String(item.previous).slice(0, 40),
          actual: item.actual == null || item.actual === "" ? null : String(item.actual).slice(0, 40),
          unit: item.unit == null || item.unit === "" ? null : String(item.unit).slice(0, 80),
        });
      }
      events.sort((a, b) => a.scheduledAt.localeCompare(b.scheduledAt));
      return {
        events: events.slice(0, 24),
        source: "XOOMAR · calendarios de agencias de EE. UU.",
        empty: events.length === 0,
        note: events.length ? "Horarios de la fuente. El pronóstico de consenso no viene incluido." : "Sin eventos en la ventana consultada.",
        nextReleaseAt: payload.nextReleaseAt || null,
        retrieved_at: nowIso(),
      };
    }, 6 * 3600000);
  } catch {
    return { events: [], source: null, empty: true, note: "Calendario macro no disponible. No se inventan eventos.", retrieved_at: nowIso() };
  }
}

async function futuresContext() {
  return cached("futures:btc", 45000, async () => {
    let lastError = null;
    for (const host of ["https://fapi.binance.com", "https://www.binance.com"]) {
      try {
        const premium = await httpJson(host + "/fapi/v1/premiumIndex?symbol=BTCUSDT", 8000);
        const openInterest = await httpJson(host + "/fapi/v1/openInterest?symbol=BTCUSDT", 8000);
        return { premium, openInterest, retrieved_at: nowIso() };
      } catch (error) { lastError = error; }
    }
    throw lastError || new Error("Futuros no disponibles");
  }, 180000);
}

async function fearGreed() {
  return cached("fear-greed", 300000, () => httpJson("https://api.alternative.me/fng/?limit=1&format=json"), 900000);
}

async function geoblockStatus() {
  return cached("geoblock", 300000, async () => {
    const data = await httpJson("https://polymarket.com/api/geoblock", 8000);
    return {
      blocked: Boolean(data.blocked),
      country: String(data.country || "").slice(0, 8),
      region: String(data.region || "").slice(0, 16),
      scope: "server",
      note: "Comprobado desde la IP del servidor, no desde la del visitante.",
      retrieved_at: nowIso(),
    };
  }, 900000);
}

function outcomeFromMarket(market) {
  const prices = parseArray(market?.outcomePrices).map(Number);
  const outcomes = parseArray(market?.outcomes);
  if (prices.length < 2 || outcomes.length < 2 || prices.some((n) => !Number.isFinite(n))) return null;
  if (Math.max(...prices) < 0.95) return null;
  const winner = String(outcomes[prices.indexOf(Math.max(...prices))]).toUpperCase();
  return winner === "UP" || winner === "DOWN" ? winner : null;
}

async function resolveWindow(start) {
  const official = await officialWindow(start);
  let outcome = null;
  let source = null;
  if (official.finalPrice != null && official.priceToBeat != null) {
    outcome = official.finalPrice >= official.priceToBeat ? "UP" : "DOWN";
    source = "gamma-eventMetadata";
  } else {
    const payload = await gammaEvents("btc-updown-5m-" + start);
    outcome = outcomeFromMarket(payload[0]?.markets?.[0]);
    source = outcome ? "gamma-outcomePrices" : null;
  }
  if (!outcome) return;
  await sql(
    `UPDATE window_log SET outcome=$1, resolved_at=$2, resolution_source=$3, final_price=$4, price_to_beat=COALESCE(price_to_beat, $5)
     WHERE window_start=$6 AND outcome IS NULL`,
    [outcome, nowIso(), source, official.finalPrice, official.priceToBeat, start],
  );
  if (official.finalPrice != null) {
    await sql(
      "UPDATE window_log SET final_price=$1, resolution_source=$2, outcome=$3 WHERE window_start=$4 AND final_price IS NULL",
      [official.finalPrice, "gamma-eventMetadata", outcome, start],
    );
  }
}

export async function recordPaperWindow() {
  const barrier = await barrierSnapshot();
  const start = barrier.windowStart;
  let market = { found: false };
  try { market = await polymarketEvent("btc-updown-5m-" + start); } catch { /* book optional for the log */ }
  const askUp = asFloat(market.up?.ask);
  const askDown = asFloat(market.down?.ask);
  const bidUp = asFloat(market.up?.bid);
  const bidDown = asFloat(market.down?.bid);
  const spreadUp = askUp != null && bidUp != null ? askUp - bidUp : null;
  const pUp = barrier.pUp;
  const costUp = feeCost(askUp);
  const costDown = feeCost(askDown);
  const edgeUp = pUp != null && costUp != null ? pUp - costUp : null;
  const edgeDown = pUp != null && costDown != null ? (1 - pUp) - costDown : null;
  let candidate = "NO APOSTAR";
  if (edgeUp != null && edgeUp >= 0.03) candidate = "UP";
  else if (edgeDown != null && edgeDown >= 0.03) candidate = "DOWN";
  const existing = await sql("SELECT window_start, price_to_beat FROM window_log WHERE window_start=$1", [start]);
  if (existing.length && barrier.official && barrier.priceToBeat != null && existing[0].price_to_beat == null) {
    await sql(
      "UPDATE window_log SET strike=$1, strike_source=$2, price_to_beat=$3 WHERE window_start=$4 AND outcome IS NULL AND price_to_beat IS NULL",
      [barrier.strike, barrier.source, barrier.priceToBeat, start],
    );
  }
  if (!existing.length && barrier.official && barrier.strikeReady && pUp != null) {
    await sql(
      `INSERT INTO window_log(window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down, candidate, decision, bid_up, bid_down, price_to_beat, spread_up)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
       ON CONFLICT (window_start) DO NOTHING`,
      [start, nowIso(), barrier.strike, barrier.source, barrier.spot, pUp, askUp, askDown, candidate, "ABSTENERSE", bidUp, bidDown, barrier.priceToBeat, spreadUp],
    );
  }
  const pending = await sql(
    "SELECT window_start FROM window_log WHERE window_start < $1 AND (outcome IS NULL OR final_price IS NULL) ORDER BY window_start DESC LIMIT 12",
    [start],
  );
  for (const row of pending) {
    try { await resolveWindow(Number(row.window_start)); } catch { /* next poll retries */ }
  }
}

function bucketLabel(pUp) {
  const edge = Math.min(9, Math.max(0, Math.floor(pUp * 10)));
  return `${edge * 10}-${edge * 10 + 10}%`;
}

export async function paperSummary() {
  const rows = await sql(
    `SELECT window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down, bid_up, bid_down,
            spread_up, candidate, decision, outcome, resolved_at, resolution_source, price_to_beat, final_price
     FROM window_log ORDER BY window_start DESC`,
  );
  const resolved = rows.filter((row) => row.outcome);
  let hits = 0, brier = 0, n = 0, pnl = 0, bets = 0, spreadPaid = 0;
  const buckets = {};
  for (const row of resolved) {
    const outcomeUp = row.outcome === "UP" ? 1 : 0;
    if (row.p_up != null) {
      const pUp = Number(row.p_up);
      brier += (pUp - outcomeUp) ** 2;
      n += 1;
      if ((pUp >= 0.5 ? "UP" : "DOWN") === row.outcome) hits += 1;
      const label = bucketLabel(pUp);
      buckets[label] ??= { n: 0, predicted: 0, up: 0 };
      buckets[label].n += 1;
      buckets[label].predicted += pUp;
      buckets[label].up += outcomeUp;
    }
    if (row.candidate === "UP" || row.candidate === "DOWN") {
      const ask = row.candidate === "UP" ? asFloat(row.ask_up) : asFloat(row.ask_down);
      const bid = row.candidate === "UP" ? asFloat(row.bid_up) : asFloat(row.bid_down);
      const cost = feeCost(ask);
      if (cost) {
        bets += 1;
        pnl += row.candidate === row.outcome ? 1 - cost : -cost;
        if (bid != null && ask != null) spreadPaid += Math.max(0, ask - bid);
      }
    }
  }
  const calibration = [];
  for (let i = 0; i < 10; i++) {
    const label = `${i * 10}-${i * 10 + 10}%`;
    const bucket = buckets[label];
    calibration.push(bucket
      ? { bucket: label, n: bucket.n, meanPredicted: bucket.predicted / bucket.n, observedUp: bucket.up / bucket.n }
      : { bucket: label, n: 0, meanPredicted: null, observedUp: null });
  }
  let lastCronAt = null;
  let cronRuns = 0;
  try {
    const cron = await sql("SELECT last_run_at, runs FROM paper_cron WHERE id=1");
    lastCronAt = cron[0]?.last_run_at || null;
    cronRuns = cron[0] ? Number(cron[0].runs) : 0;
  } catch {
    /* migration may still be applying on a fresh process */
  }
  return {
    windows: rows.slice(0, 40),
    resolved: resolved.length,
    recorded: rows.length,
    targetWindows: 2000,
    remainingToTarget: Math.max(0, 2000 - resolved.length),
    directionHits: hits,
    directionN: n,
    hitRate: n ? hits / n : null,
    brier: n ? brier / n : null,
    paperBets: bets,
    paperPnlPerShare: bets ? pnl : null,
    spreadPaidPerShare: bets ? spreadPaid / bets : null,
    calibration,
    calibrated: false,
    csv: "/api/paper.csv",
    note: "Registro en papel con barrera oficial cuando Gamma la publica. El P&L usa el ask y la comisión taker; el spread ya está dentro del ask. No autoriza dinero real. Meta: 2,000 ventanas resueltas.",
    firstWindow: resolved.length ? Number(resolved[resolved.length - 1].window_start) : null,
    lastWindow: resolved.length ? Number(resolved[0].window_start) : null,
    lastCronAt,
    cronRuns,
  };
}

async function markPaperCron(windowStart) {
  const existing = await sql("SELECT runs FROM paper_cron WHERE id=1");
  if (existing.length) {
    await sql(
      "UPDATE paper_cron SET last_run_at=$1, last_window=$2, runs=$3 WHERE id=1",
      [nowIso(), windowStart, Number(existing[0].runs) + 1],
    );
  } else {
    await sql(
      "INSERT INTO paper_cron(id, last_run_at, last_window, runs) VALUES (1,$1,$2,1)",
      [nowIso(), windowStart],
    );
  }
}

export async function paperStats() {
  const summary = await paperSummary();
  const cron = await sql("SELECT last_run_at, last_window, runs FROM paper_cron WHERE id=1");
  const first = summary.firstWindow;
  const last = summary.lastWindow;
  return {
    resolved: summary.resolved,
    recorded: summary.recorded,
    hitRate: summary.hitRate,
    directionHits: summary.directionHits,
    directionN: summary.directionN,
    brier: summary.brier,
    calibration: summary.calibration,
    paperPnlPerShare: summary.paperPnlPerShare,
    paperBets: summary.paperBets,
    firstWindow: first,
    lastWindow: last,
    firstWindowAt: first ? new Date(first * 1000).toISOString() : null,
    lastWindowAt: last ? new Date(last * 1000).toISOString() : null,
    targetWindows: summary.targetWindows,
    readyToJudge: summary.resolved >= summary.targetWindows,
    lastCronAt: cron[0]?.last_run_at || null,
    cronRuns: cron[0] ? Number(cron[0].runs) : 0,
  };
}

function statsTokenOk(provided) {
  const expected = process.env.PAPER_STATS_TOKEN?.trim() || "";
  if (!expected || !provided) return false;
  return timingSafeEqual(
    createHash("sha256").update(provided).digest(),
    createHash("sha256").update(expected).digest(),
  );
}

function cronSecretOk(request) {
  const expected = (process.env.CRON_SECRET || "").trim();
  const header = request.headers.get("authorization") || "";
  const provided = header.toLowerCase().startsWith("bearer ") ? header.slice(7).trim() : "";
  if (!expected || !provided) return false;
  return timingSafeEqual(
    createHash("sha256").update(provided).digest(),
    createHash("sha256").update(expected).digest(),
  );
}

export function startPaperLoop() {
  if (cache.paperLoop) return;
  if (process.env.NEXT_PHASE === "phase-production-build" || process.env.npm_lifecycle_event === "build") return;
  cache.paperLoop = true;
  const tick = async () => {
    try {
      await recordPaperWindow();
      const start = Math.floor(Date.now() / 1000);
      await markPaperCron(start - (start % 300));
      await notifyMilestones(await paperStats());
    } catch {
      /* the next tick retries */
    }
  };
  tick();
  cache.paperTimer = setInterval(tick, 60_000);
  const warmTwap = () => { refreshTwap().catch(() => {}); };
  warmTwap();
  cache.twapTimer = setInterval(warmTwap, 4000);
}

export async function paperCsv() {
  const rows = await sql("SELECT * FROM window_log ORDER BY window_start ASC");
  const header = ["window_start", "recorded_at", "strike", "strike_source", "price_to_beat", "final_price", "spot", "p_up", "bid_up", "ask_up", "bid_down", "ask_down", "spread_up", "candidate", "decision", "outcome", "resolution_source", "resolved_at"];
  const lines = [header.join(",")];
  for (const row of rows) {
    lines.push(header.map((key) => {
      const text = row[key] == null ? "" : String(row[key]);
      return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
    }).join(","));
  }
  return lines.join("\n") + "\n";
}

function clientIp(request) {
  const forwarded = request.headers.get("x-forwarded-for") || "";
  return forwarded.split(",")[0].trim().slice(0, 80) || "local";
}

function previewWrite(identity) {
  return identity?.verified && identity.stage === "preview";
}

export async function handleApi(request) {
  startPaperLoop();
  const url = new URL(request.url);
  const path = url.pathname;
  try {
    if (request.method === "GET" && path === "/api/health") {
      return Response.json({ ok: true, app: "5TC", version: VERSION, auth: "identity", time: nowIso() });
    }
    if (request.method === "GET" && path === "/api/news") return Response.json(await gdeltNews());
    if (request.method === "GET" && path === "/api/macro") return Response.json(await macroCalendar());
    if (request.method === "GET" && path === "/api/futures") return Response.json(await futuresContext());
    if (request.method === "GET" && path === "/api/fng") return Response.json(await fearGreed());
    if (request.method === "GET" && path === "/api/polymarket") return Response.json(await polymarketEvent(url.searchParams.get("slug") || ""));
    if (request.method === "GET" && path === "/api/twap") {
      recordPaperWindow().catch(() => {});
      return Response.json(await barrierSnapshot());
    }
    if (request.method === "GET" && path === "/api/geoblock") return Response.json(await geoblockStatus());
    if (request.method === "GET" && path === "/api/paper") {
      recordPaperWindow().catch(() => {});
      return Response.json(await paperSummary());
    }
    if (request.method === "GET" && path === "/api/paper/stats") {
      if (!(process.env.PAPER_STATS_TOKEN || "").trim()) {
        return Response.json({ error: "PAPER_STATS_TOKEN no está configurado." }, { status: 503 });
      }
      const provided = request.headers.get("x-paper-stats-token") || "";
      if (!statsTokenOk(provided)) {
        return Response.json({ error: "Token de estadísticas no válido." }, { status: 401 });
      }
      return Response.json(await paperStats(), { headers: { "cache-control": "private, no-store" } });
    }
    if ((request.method === "GET" || request.method === "POST") && path === "/api/cron/paper") {
      if (!(process.env.CRON_SECRET || "").trim()) {
        return Response.json({ error: "CRON_SECRET no está configurado." }, { status: 503 });
      }
      if (!cronSecretOk(request)) {
        return Response.json({ error: "Cron no autorizado." }, { status: 401 });
      }
      await recordPaperWindow();
      const start = Math.floor(Date.now() / 1000);
      await markPaperCron(start - (start % 300));
      const stats = await paperStats();
      await notifyMilestones(stats);
      return Response.json({ ok: true, recorded: stats.recorded, resolved: stats.resolved, lastCronAt: stats.lastCronAt, cronRuns: stats.cronRuns });
    }
    if (request.method === "GET" && path === "/api/paper.csv") {
      return new Response(await paperCsv(), {
        headers: { "content-type": "text/csv; charset=utf-8", "content-disposition": "attachment; filename=5tc-paper.csv", "cache-control": "no-store" },
      });
    }
    if (request.method === "GET" && path === "/api/admin/stats") {
      const identity = await requireIdentity(request);
      if (identity instanceof Response) return identity;
      const today = new Date().toISOString().slice(0, 10);
      const total = await sql("SELECT COUNT(*)::int AS n FROM page_views");
      const todayViews = await sql("SELECT COUNT(*)::int AS n FROM page_views WHERE day=$1", [today]);
      const uniqueToday = await sql("SELECT COUNT(*)::int AS n FROM unique_visitors WHERE day=$1", [today]);
      const uniqueTotal = await sql("SELECT COUNT(DISTINCT visitor_hash)::int AS n FROM unique_visitors");
      const totalComments = await sql("SELECT COUNT(*)::int AS n FROM comments");
      const comments = await sql("SELECT name, email, message, created_at, email_sent FROM comments ORDER BY id DESC LIMIT 30");
      return Response.json({
        total_views: total[0]?.n || 0,
        unique_total: uniqueTotal[0]?.n || 0,
        unique_today: uniqueToday[0]?.n || 0,
        today_views: todayViews[0]?.n || 0,
        total_comments: totalComments[0]?.n || 0,
        comments,
        viewer: identity.name || "",
      }, { headers: { "cache-control": "private, no-store" } });
    }
    if (request.method === "POST" && path === "/api/visit") {
      const identity = await getIdentity(request);
      if (!previewWrite(identity)) {
        const day = new Date().toISOString().slice(0, 10);
        const agent = (request.headers.get("user-agent") || "").slice(0, 300);
        const digest = createHash("sha256").update(clientIp(request) + "|" + agent).digest("hex");
        const created = nowIso();
        await sql("INSERT INTO page_views(day, visitor_hash, created_at) VALUES ($1,$2,$3)", [day, digest, created]);
        await sql("INSERT INTO unique_visitors(day, visitor_hash, first_seen) VALUES ($1,$2,$3) ON CONFLICT DO NOTHING", [day, digest, created]);
      }
      return Response.json({ ok: true }, { status: 202 });
    }
    if (request.method === "POST" && path === "/api/comments") {
      const payload = await request.json();
      if (String(payload.website || "").trim()) return Response.json({ ok: true, email_sent: false }, { status: 202 });
      const name = String(payload.name || "").replace(/[\r\n\x00]+/g, " ").trim().slice(0, 60);
      const email = String(payload.email || "").replace(/[\r\n\x00]+/g, " ").trim().slice(0, 120);
      const message = String(payload.message || "").replace(/\x00/g, "").trim();
      if (message.length < 12 || message.length > 2000) return Response.json({ error: "El comentario debe tener entre 12 y 2000 caracteres." }, { status: 400 });
      if (email && !/^[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+$/.test(email)) return Response.json({ error: "El correo indicado no parece válido." }, { status: 400 });
      const ip = clientIp(request);
      const now = Date.now();
      const recent = (cache.desk.comments.get(ip) || []).filter((stamp) => now - stamp < 900000);
      if (recent.length >= 4) return Response.json({ error: "Límite temporal alcanzado. Prueba más tarde." }, { status: 429 });
      recent.push(now);
      cache.desk.comments.set(ip, recent);
      const identity = await getIdentity(request);
      if (!previewWrite(identity)) {
        await sql("INSERT INTO comments(name, email, message, created_at, email_sent) VALUES ($1,$2,$3,$4,0)", [name, email, message, nowIso()]);
      }
      return Response.json({ ok: true, email_sent: false, stored: true, email_queued: false }, { status: 201 });
    }
    if (request.method === "POST" && path === "/api/admin/login") {
      return Response.json({ error: "El panel publicado usa la sesión de Grok Bot. No hay contraseña propia." }, { status: 401 });
    }
    return Response.json({ error: "Ruta no encontrada." }, { status: 404 });
  } catch (error) {
    const status = error.status === 400 ? 400 : 502;
    return Response.json({ error: status === 400 ? error.message : "Fuente externa temporalmente no disponible." }, { status });
  }
}
