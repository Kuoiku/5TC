import { createHash, timingSafeEqual } from "node:crypto";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { sql } from "./db.mjs";
import { notifyMilestones } from "./milestones.mjs";
import { adjustAfterResult, blendLowConviction, earlyMarketProb, evaluate, features, lowConviction, marketProb, parseWeights, predict, sideIfEdge, update } from "./learn.mjs";
import { BATCH, analyze, cycleLine, loadHoldout, runCycle } from "./learn_cycle.mjs";
import { DEADLINE_S, DEFAULT_COMMIT_S, WINDOW_S, chooseTiming, clockElapsed, commitSecond, confidenceOf, lessons, lockedPnl, nextLock, pagePrice, postmortem, pricesMatch, publicModelDecision, publicSide } from "./decide.mjs";
import { getIdentity, requireIdentity } from "../cursor/identity.js";

const VERSION = "2.7.1";
const WINDOWS_BASE = 8589;
const TRAINED_THROUGH = 1798819200;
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

function canonicalJson(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  const keys = Object.keys(value).sort();
  return "{" + keys.map((key) => JSON.stringify(key) + ":" + canonicalJson(value[key])).join(",") + "}";
}

function asFloat(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function btcPrice(value) {
  const n = asFloat(value);
  return n != null && n > 0 ? n : null;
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

async function httpJson(url, timeoutMs = 4000) {
  const budget = Math.min(Number(timeoutMs) || 4000, 4000);
  let lastError = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const response = await fetch(url, {
        headers: { "User-Agent": "5TC-BTC-Decision-Desk/1.11", Accept: "application/json" },
        signal: AbortSignal.timeout(budget),
        cache: "no-store",
      });
      if (!response.ok) {
        const error = new Error("HTTP " + response.status);
        error.status = response.status;
        throw error;
      }
      return await response.json();
    } catch (error) {
      lastError = error;
      const status = error?.status;
      if (status && status < 500 && status !== 429) throw error;
      await new Promise((resolve) => setTimeout(resolve, 120 * (attempt + 1)));
    }
  }
  throw lastError || new Error("sin respuesta");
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
  return ask + 0.01;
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

function isoZ(stamp) {
  return new Date(stamp * 1000).toISOString().replace(/\.\d{3}Z$/, "Z");
}

async function polymarketLiveTwap(start) {
  return cached("poly-twap:" + start, 1000, async () => {
    const query = new URLSearchParams({
      symbol: "BTC",
      eventStartTime: isoZ(start),
      twapEnabled: "true",
      historySeed: "true",
      twapLookbackSeconds: "60",
      variant: "fiveminute",
      endDate: isoZ(start + 300),
    });
    let price = null;
    let timestamp = null;
    let stale = false;
    let source = "polymarket-price-history-twap60";
    try {
      const payload = await httpJson("https://polymarket.com/api/crypto/price-history?" + query, 8000);
      const last = Array.isArray(payload) && payload.length ? payload[payload.length - 1] : null;
      price = btcPrice(last?.value);
      timestamp = last?.timestamp ?? null;
    } catch { price = null; }
    if (price == null) {
      try {
        const previous = await httpJson("https://polymarket.com/api/crypto/price-history?" + new URLSearchParams({
          symbol: "BTC",
          eventStartTime: isoZ(start - 300),
          twapEnabled: "true",
          historySeed: "true",
          twapLookbackSeconds: "60",
          variant: "fiveminute",
          endDate: isoZ(start),
        }), 8000);
        const last = Array.isArray(previous) && previous.length ? previous[previous.length - 1] : null;
        price = btcPrice(last?.value);
        timestamp = last?.timestamp ?? null;
        stale = price != null;
        if (stale) source = "polymarket-price-history-twap60-previous";
      } catch { price = null; }
    }
    let openPrice = null;
    try {
      const opened = await httpJson("https://polymarket.com/api/crypto/crypto-price?" + new URLSearchParams({
        symbol: "BTC",
        eventStartTime: isoZ(start),
        variant: "fiveminute",
        endDate: isoZ(start + 300),
        twapEnabled: "true",
        twapLookbackSeconds: "60",
      }), 8000);
      openPrice = btcPrice(opened?.openPrice);
    } catch { /* the history point is still usable */ }
    if (price == null && openPrice == null) throw new Error("Polymarket no devolvió el historial TWAP");
    return { price, timestamp, openPrice, stale, source };
  }, 8000);
}

async function officialWindow(start) {
  return cached("official:" + start, 1000, async () => {
    const events = await gammaEvents("btc-updown-5m-" + start);
    const meta = events[0]?.eventMetadata && typeof events[0].eventMetadata === "object" ? events[0].eventMetadata : {};
    let beat = btcPrice(meta.priceToBeat);
    const final = btcPrice(meta.finalPrice);
    let source = beat != null ? "gamma-priceToBeat" : null;
    if (beat == null) {
      const previous = await gammaEvents("btc-updown-5m-" + (start - 300));
      const prevFinal = btcPrice(previous[0]?.eventMetadata?.finalPrice);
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
  let live = { price: null, openPrice: null, timestamp: null, stale: false };
  try { live = await polymarketLiveTwap(start); } catch { live = { price: null, openPrice: null, timestamp: null, stale: false }; }
  const gammaBeat = official.official ? official.priceToBeat : null;
  const pageBeat = gammaBeat ?? live.openPrice;
  const strike = pageBeat ?? estimated.strike;
  const price = live.price;
  const pUp = price && strike && estimated.sigma1m != null ? probUp(price, strike, estimated.sigma1m, estimated.secondsLeft, price) : null;
  const officialOk = gammaBeat != null;
  const beatMatch = gammaBeat != null ? pricesMatch(pageBeat, gammaBeat) : pricesMatch(pageBeat, live.openPrice);
  return {
    ...estimated,
    official: officialOk,
    officialStrike: officialOk,
    currentPriceOfficial: price != null,
    source: officialOk ? official.source : (pageBeat != null ? "polymarket-openPrice" : "binance-1s-estimated"),
    label: officialOk && price != null
      ? "Price to beat oficial de Gamma. Precio actual: último TWAP Chainlink de 60 s que Polymarket publica en su historial público."
      : "Falta el price to beat de Gamma o el TWAP público de Polymarket. No se sustituye por Binance.",
    strike,
    strikeReady: strike != null,
    estimatedStrike: estimated.strike,
    priceToBeat: gammaBeat ?? pageBeat,
    gammaPriceToBeat: gammaBeat,
    pageOpenPrice: live.openPrice,
    finalPrice: official.finalPrice,
    spot: price,
    twapNow: price,
    livePrice: price,
    livePriceAt: live.timestamp,
    liveStale: Boolean(live.stale),
    binanceEstimate: estimated.twapNow ?? estimated.spot,
    pUp,
    distance: price != null && strike != null ? price - strike : null,
    liveChainlink: price != null,
    priceCheck: {
      priceToBeatShown: pagePrice(officialOk || pageBeat != null ? strike : null),
      priceToBeatPoly: pagePrice(gammaBeat ?? live.openPrice),
      priceToBeatMatch: Boolean(beatMatch && pageBeat != null),
      liveShown: pagePrice(price),
      livePoly: pagePrice(live.price),
      liveMatch: pricesMatch(price, live.price),
      note: beatMatch && price != null
        ? "Price to beat coincide con Gamma. El precio actual es el último TWAP del historial público que Polymarket carga para Current Price, con los mismos dos decimales."
        : "La comprobación con Polymarket todavía no cierra: falta Gamma o el historial TWAP público.",
    },
    liveChainlinkNote: "El socket antiguo wss://ws-live-data.polymarket.com ya no entrega precios. El tick PolyBolt pide credenciales CLOB y una clave Chainlink. El precio en vivo de esta mesa es el último punto del historial TWAP público de Polymarket.",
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
        const data = await httpJson("https://api.gdeltproject.org/api/v2/doc/doc?" + params, 12000);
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
      const failed = { articles: [], provider: "GDELT DOC 2.0", note: "GDELT no respondió. No se inventan titulares.", retrieved_at: nowIso() };
      cache.desk.memory.set("news:bitcoin", { at: Date.now(), value: failed });
      return failed;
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
  if (outcome) {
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
    await sql("UPDATE shadow_log SET outcome=$1 WHERE window_start=$2 AND outcome IS NULL", [outcome, start]);
  }
  await fillMissingWindowPrices(start, official.finalPrice, official.priceToBeat);
}

function positivePrice(value) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : null;
}

async function fillMissingWindowPrices(start, finalPrice, beat) {
  const rows = await sql(
    `SELECT price_to_beat, live_price, spot, strike, final_price, decision_elapsed
     FROM window_log WHERE window_start=$1`,
    [start],
  );
  const row = rows[0];
  if (!row) return;
  let priceToBeat = positivePrice(row.price_to_beat) || positivePrice(beat) || positivePrice(row.strike);
  let live = positivePrice(row.live_price) || positivePrice(row.spot);
  if (live == null) {
    let ticks = [];
    if (row.decision_elapsed != null) {
      ticks = await sql(
        `SELECT live_price, price_to_beat FROM window_tick
         WHERE window_start=$1 AND live_price IS NOT NULL
         ORDER BY ABS(elapsed - $2) LIMIT 1`,
        [start, Number(row.decision_elapsed)],
      );
    }
    if (!ticks.length) {
      ticks = await sql(
        `SELECT live_price, price_to_beat FROM window_tick
         WHERE window_start=$1 AND live_price IS NOT NULL
         ORDER BY elapsed DESC LIMIT 1`,
        [start],
      );
    }
    if (ticks[0]) {
      live = positivePrice(ticks[0].live_price);
      priceToBeat = priceToBeat || positivePrice(ticks[0].price_to_beat);
    }
  }
  const storedFinal = positivePrice(row.final_price) || positivePrice(finalPrice);
  await sql(
    `UPDATE window_log SET
       price_to_beat=COALESCE(price_to_beat, $2),
       live_price=COALESCE(live_price, $3),
       spot=COALESCE(spot, $3),
       final_price=COALESCE(final_price, $4)
     WHERE window_start=$1`,
    [start, priceToBeat, live, storedFinal],
  );
}

const collectorOwner = `${process.pid}-${Math.random().toString(16).slice(2)}`;
const collectorLeaseS = 8;

async function claimCollectorLease() {
  const now = Date.now() / 1000;
  await sql(
    `INSERT INTO collector_lease(id, owner, heartbeat_at) VALUES (1, '', 0)
     ON CONFLICT (id) DO NOTHING`,
  );
  const rows = await sql(
    `UPDATE collector_lease
     SET owner=$1, heartbeat_at=$2
     WHERE id=1 AND (owner=$1 OR owner='' OR heartbeat_at < $3)
     RETURNING owner`,
    [collectorOwner, now, now - collectorLeaseS],
  );
  return rows.length > 0;
}

async function seedPretrained() {
  let payload;
  try {
    payload = JSON.parse(await readFile(new URL("../model/pretrained.json", import.meta.url), "utf8"));
  } catch {
    return;
  }
  const weights = payload?.weights;
  const learned = Number(payload?.windowsLearned);
  if (!Array.isArray(weights) || weights.length !== 4 || !Number.isFinite(learned)) return;
  if (!payload.sha256) return;
  let sidecar = "";
  try { sidecar = (await readFile(new URL("../model/pretrained.sha256", import.meta.url), "utf8")).trim(); } catch { return; }
  if (sidecar !== payload.sha256) return;
  // El digest canónico lo calcula Python. Node solo exige que pretrained.sha256 coincida con el JSON.
  const state = await sql("SELECT windows_learned FROM model_state WHERE id=1");
  if (state[0] && Number(state[0].windows_learned) >= learned) return;
  await sql(
    `INSERT INTO model_state(id, weights, windows_learned, updated_at) VALUES (1,$1,$2,$3)
     ON CONFLICT (id) DO UPDATE SET weights=$1, windows_learned=$2, updated_at=$3`,
    [JSON.stringify(weights), learned, nowIso()],
  );
  const timing = await sql("SELECT id FROM timing_state WHERE id=1");
  if (!timing.length && payload.commitSecond != null) {
    await sql(
      "INSERT INTO timing_state(id, commit_second, samples, reason, updated_at) VALUES (1,$1,0,$2,$3)",
      [commitSecond(payload.commitSecond), "Segundo elegido en el backlearning histórico por P&L tras comisión.", nowIso()],
    );
  }
}

async function backfillMissedWindows() {
  const now = Math.floor(Date.now() / 1000);
  const current = now - (now % 300);
  const bounds = await sql("SELECT MIN(window_start) AS first FROM window_log WHERE COALESCE(missed, 0)=0");
  if (!bounds[0] || bounds[0].first == null) return;
  const floor = Math.max(current - 7 * 86400, Number(bounds[0].first));
  const haveRows = await sql("SELECT window_start FROM window_log WHERE window_start>=$1 AND window_start<$2", [floor, current]);
  const have = new Set(haveRows.map((row) => Number(row.window_start)));
  const deadline = Date.now() + 1600;
  for (let start = floor; start < current && Date.now() < deadline; start += 300) {
    if (have.has(start)) continue;
    try {
      const official = await officialWindow(start);
      let outcome = null;
      let source = null;
      if (official.finalPrice != null && official.priceToBeat != null) {
        outcome = official.finalPrice >= official.priceToBeat ? "UP" : "DOWN";
        source = "gamma-eventMetadata";
      }
      if (!outcome) continue;
      await sql(
        `INSERT INTO window_log(window_start, recorded_at, strike, strike_source, decision, outcome, resolved_at, resolution_source, price_to_beat, final_price, locked, shadow_side, missed)
         VALUES ($1,$2,$3,'gamma-backfill','ABSTENERSE',$4,$5,$6,$7,$8,1,'ABSTENERSE',1)
         ON CONFLICT (window_start) DO NOTHING`,
        [start, nowIso(), official.priceToBeat, outcome, nowIso(), "missed-no-decision:" + source, official.priceToBeat, official.finalPrice],
      );
    } catch {
      /* the next cycle retries */
    }
  }
}

export async function recordPaperWindow() {
  if (!(await claimCollectorLease())) return;
  try { await seedPretrained(); } catch { /* the live state stays */ }
  const barrier = await barrierSnapshot();
  const start = barrier.windowStart;
  const elapsed = Math.max(0, Math.floor(Date.now() / 1000) - start);
  let market = { found: false };
  try { market = await polymarketEvent("btc-updown-5m-" + start); } catch { /* book optional for the log */ }
  const askUp = asFloat(market.up?.ask);
  const askDown = asFloat(market.down?.ask);
  const bidUp = asFloat(market.up?.bid);
  const bidDown = asFloat(market.down?.bid);
  const spreadUp = askUp != null && bidUp != null ? askUp - bidUp : null;
  const book = {
    ask_up: askUp, ask_down: askDown, bid_up: bidUp, bid_down: bidDown,
    price_to_beat: barrier.priceToBeat, spot: barrier.livePrice, p_up: barrier.pUp,
    window_start: start, recorded_at: nowIso(),
  };
  const pMarket = marketProb(book);
  const pEarlyMarket = earlyMarketProb(book);
  const stateRows = await sql("SELECT weights, windows_learned, low_conviction_blend FROM model_state WHERE id=1");
  const weights = parseWeights(stateRows[0]?.weights);
  const seen = stateRows[0] ? Number(stateRows[0].windows_learned) : 0;
  const feats = features(book);
  let pLearned = predict(weights, feats, pMarket, seen);
  if (Number(stateRows[0]?.low_conviction_blend)) {
    pLearned = blendLowConviction(pLearned, pMarket, lowConviction(book));
  }
  const shadowNow = sideIfEdge(pLearned, askUp, askDown, seen) || "ABSTENERSE";
  const picked = publicModelDecision(pLearned, pMarket, barrier.pUp, barrier.livePrice, barrier.priceToBeat);
  const sideNow = elapsed >= DEADLINE_S && picked.side ? picked.side : "WAIT";
  const timing = await sql("SELECT commit_second FROM timing_state WHERE id=1");
  const chosen = commitSecond(timing[0]?.commit_second ?? DEFAULT_COMMIT_S);
  const existing = await sql("SELECT window_start, locked, decision FROM window_log WHERE window_start=$1", [start]);
  const already = existing.length && Number(existing[0].locked) === 1 && (existing[0].decision === "UP" || existing[0].decision === "DOWN");
  if (elapsed < WINDOW_S && barrier.livePrice != null) {
    await sql(
      `INSERT INTO window_tick(window_start, elapsed, captured_at, live_price, price_to_beat, p_up, p_market, ask_up, ask_down, side, shadow_side)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
       ON CONFLICT (window_start, elapsed) DO UPDATE SET captured_at=$3, live_price=$4, price_to_beat=$5, p_up=$6, p_market=$7, ask_up=$8, ask_down=$9, side=$10, shadow_side=$11`,
      [start, elapsed, nowIso(), barrier.livePrice, barrier.priceToBeat, pLearned, pMarket, askUp, askDown, sideNow, shadowNow],
    );
  }
  cache.lockSnap = {
    start, pUp: barrier.pUp, live: barrier.livePrice, beat: barrier.priceToBeat, sigma: barrier.sigma1m,
    market: pEarlyMarket, side: picked.side, confidence: picked.confidence,
  };
  const choice = nextLock(elapsed, already, barrier.pUp, barrier.livePrice, barrier.priceToBeat, barrier.sigma1m, pEarlyMarket, picked.side, picked.confidence);
  if (choice.side) {
    const side = choice.side;
    const shadow = shadowNow;
    const confidence = choice.confidence;
    const early = choice.early ? 1 : 0;
    if (existing.length) {
      await sql(
        `UPDATE window_log SET locked=1, decision=$2, candidate=$2, decision_elapsed=$3, confidence=$4, live_price=$5, features=$6, shadow_side=$7, p_up=$8, ask_up=$9, ask_down=$10, spot=$5, price_to_beat=COALESCE(price_to_beat, $11), early_lock=$12
         WHERE window_start=$1 AND (locked=0 OR decision NOT IN ('UP','DOWN'))`,
        [start, side, elapsed, confidence, barrier.livePrice, JSON.stringify(feats), shadow, pLearned, askUp, askDown, barrier.priceToBeat, early],
      );
    } else {
      await sql(
        `INSERT INTO window_log(window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down, candidate, decision, bid_up, bid_down, price_to_beat, spread_up, locked, decision_elapsed, confidence, live_price, features, shadow_side, early_lock)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,1,$15,$16,$17,$18,$19,$20)
         ON CONFLICT (window_start) DO NOTHING`,
        [start, nowIso(), barrier.strike, barrier.source || "polymarket", barrier.livePrice, pLearned, askUp, askDown, side, side, bidUp, bidDown, barrier.priceToBeat, spreadUp, elapsed, confidence, barrier.livePrice, JSON.stringify(feats), shadow, early],
      );
    }
  }
  await sql("UPDATE window_log SET locked=1, decision_elapsed=COALESCE(decision_elapsed, 180) WHERE locked=0 AND window_start < $1", [start]);
  const pending = await sql(
    `SELECT window_start FROM window_log WHERE window_start < $1 AND (
       outcome IS NULL OR final_price IS NULL OR price_to_beat IS NULL
       OR (decision IN ('UP','DOWN') AND live_price IS NULL)
     ) ORDER BY window_start DESC LIMIT 12`,
    [start],
  );
  for (const row of pending) {
    try { await resolveWindow(Number(row.window_start)); } catch { /* next poll retries */ }
  }
  try { await syncLearner(); } catch { /* next tick retries */ }
  if (elapsed >= DEADLINE_S && elapsed < WINDOW_S) {
    try { await recordInternalShadow(start, elapsed, barrier, market, askUp, askDown); } catch { /* shadow stays internal */ }
  }
}

function twapFinalProbability(price, strike, sigma1m, secsLeft, observedSum, observedN) {
  if (![price, strike, sigma1m, secsLeft].every(Number.isFinite)) return null;
  if (price <= 0 || strike <= 0 || sigma1m < 0 || secsLeft < 0 || secsLeft > 300) return null;
  const step = sigma1m / Math.sqrt(60);
  if (secsLeft >= 60 || observedN <= 0 || observedSum == null) {
    const sd = step * Math.sqrt(Math.max(secsLeft, 1e-6));
    return normCdf((price - strike) / Math.max(sd, 1e-9));
  }
  const fixed = Math.min(60, Math.max(0, 60 - Math.floor(secsLeft)));
  const knownAvg = observedSum / observedN;
  const remain = Math.max(1, 60 - fixed);
  const mean = (knownAvg * fixed + price * remain) / 60;
  const sd = step * Math.sqrt(remain ** 3 / (3 * 60 * 60));
  return normCdf((mean - strike) / Math.max(sd, 1e-9));
}

function levels(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const level of raw) {
    const price = asFloat(level?.price);
    const size = asFloat(level?.size ?? level?.quantity);
    if (price == null || price <= 0) continue;
    out.push([price, size == null || size < 0 ? 0 : size]);
  }
  return out;
}

async function horizonProb(slug) {
  try {
    const payload = await gammaEvents(slug);
    const market = payload?.[0]?.markets?.[0];
    if (!market) return null;
    const prices = parseArray(market.outcomePrices);
    const outcomes = parseArray(market.outcomes);
    for (let i = 0; i < outcomes.length; i++) {
      if (String(outcomes[i]).toLowerCase() === "up") return asFloat(prices[i]);
    }
    return asFloat(prices[0]);
  } catch {
    return null;
  }
}

function ideaRows(rows, sideKey, probKey) {
  const out = [];
  for (const row of rows) {
    if (row.outcome !== "UP" && row.outcome !== "DOWN") continue;
    if (row[probKey] == null) continue;
    const side = row[sideKey];
    out.push({
      outcome: row.outcome,
      p_learned: Number(row[probKey]),
      p_market: row.p_market,
      shadow_side: side === "UP" || side === "DOWN" ? side : "ABSTENERSE",
      ask_up: row.ask_up,
      ask_down: row.ask_down,
    });
  }
  return out;
}

function promotedSide(twapRows, crossRows, twapSide, crossSide) {
  const opened = [];
  if (evaluate(ideaRows(twapRows, "twap_side", "p_twap")).gateOpen && (twapSide === "UP" || twapSide === "DOWN")) opened.push(twapSide);
  if (evaluate(ideaRows(crossRows, "cross_side", "p_cross")).gateOpen && (crossSide === "UP" || crossSide === "DOWN")) opened.push(crossSide);
  if (opened.length === 1) return opened[0];
  if (opened.length === 2 && opened[0] === opened[1]) return opened[0];
  return "WAIT";
}

async function shadowHistory() {
  const rows = await sql(
    `SELECT COALESCE(s.outcome, w.outcome) AS outcome, s.p_twap, s.twap_side, s.cross_side, w.ask_up, w.ask_down
     FROM shadow_log s JOIN window_log w ON w.window_start=s.window_start
     WHERE COALESCE(s.outcome, w.outcome) IN ('UP','DOWN')
     ORDER BY s.window_start ASC`,
  );
  const twapRows = [];
  const crossRows = [];
  for (const row of rows) {
    const askUp = asFloat(row.ask_up);
    const askDown = asFloat(row.ask_down);
    const market = askUp != null && askDown != null && askUp + askDown > 0 ? askUp / (askUp + askDown) : null;
    const base = { outcome: row.outcome, p_market: market, ask_up: askUp, ask_down: askDown };
    twapRows.push({ ...base, p_twap: asFloat(row.p_twap), twap_side: row.twap_side });
    crossRows.push({ ...base, p_cross: market, cross_side: row.cross_side });
  }
  return { twapRows, crossRows };
}

async function ideaSide(barrier, askUp, askDown, pMarket) {
  const now = Math.floor(Date.now() / 1000);
  const start = Number(barrier.windowStart);
  const secsLeft = Math.max(0, WINDOW_S - Math.max(0, now - start));
  const pTwap = twapFinalProbability(barrier.livePrice, barrier.priceToBeat, barrier.sigma1m, secsLeft, barrier.avgSoFar, barrier.avgSoFar ? 1 : 0);
  const twapSide = pTwap == null || askUp == null || askDown == null ? null : (sideIfEdge(pTwap, askUp, askDown, 0) || "WAIT");
  const p15 = await horizonProb("btc-updown-15m-" + (now - (now % 900)));
  const p1h = await horizonProb("btc-updown-1h-" + (now - (now % 3600)));
  let p5 = pMarket;
  if (p5 == null && askUp != null && askDown != null && askUp + askDown > 0) p5 = askUp / (askUp + askDown);
  const notes = [];
  let crossSide = null;
  if (p5 == null) notes.push("missing");
  else {
    const anchor = p15 ?? p1h;
    if (anchor != null && p5 >= 0.5 && anchor < 0.42) crossSide = "DOWN";
    else if (anchor != null && p5 < 0.5 && anchor > 0.58) crossSide = "UP";
  }
  const history = await shadowHistory();
  return promotedSide(history.twapRows, history.crossRows, twapSide, crossSide);
}

async function recordInternalShadow(start, elapsed, barrier, market, askUp, askDown) {
  const books = {};
  for (const [side, token] of [["up", market?.upToken], ["down", market?.downToken]]) {
    if (!token) {
      books[side] = { bids: [], asks: [] };
      continue;
    }
    const data = await httpJson("https://clob.polymarket.com/book?" + new URLSearchParams({ token_id: token }), 6000);
    books[side] = { bids: levels(data?.bids), asks: levels(data?.asks) };
  }
  await sql(
    `INSERT INTO book_snap(window_start, elapsed, captured_at, up_bids, up_asks, down_bids, down_asks)
     VALUES ($1,$2,$3,$4,$5,$6,$7)
     ON CONFLICT (window_start, elapsed) DO UPDATE SET captured_at=$3, up_bids=$4, up_asks=$5, down_bids=$6, down_asks=$7`,
    [start, Math.floor(elapsed), nowIso(), JSON.stringify(books.up.bids), JSON.stringify(books.up.asks), JSON.stringify(books.down.bids), JSON.stringify(books.down.asks)],
  );
  const locked = await sql("SELECT decision_elapsed FROM window_log WHERE window_start=$1 AND locked=1", [start]);
  if (locked[0]?.decision_elapsed != null && elapsed >= Number(locked[0].decision_elapsed) + 2) {
    const latUp = books.up.asks.length ? Math.min(...books.up.asks.map((row) => row[0])) : null;
    const latDown = books.down.asks.length ? Math.min(...books.down.asks.map((row) => row[0])) : null;
    await sql(
      `INSERT INTO shadow_log(window_start, captured_at, latency_ask_up, latency_ask_down)
       VALUES ($1,$2,$3,$4)
       ON CONFLICT (window_start) DO UPDATE SET latency_ask_up=COALESCE(shadow_log.latency_ask_up, $3), latency_ask_down=COALESCE(shadow_log.latency_ask_down, $4)`,
      [start, nowIso(), latUp, latDown],
    );
  }
  const secsLeft = Math.max(0, WINDOW_S - elapsed);
  const pTwap = twapFinalProbability(barrier.livePrice, barrier.priceToBeat, barrier.sigma1m, secsLeft, barrier.avgSoFar, barrier.avgSoFar ? 1 : 0);
  const now = Math.floor(Date.now() / 1000);
  const p15 = await horizonProb("btc-updown-15m-" + (now - (now % 900)));
  const p1h = await horizonProb("btc-updown-1h-" + (now - (now % 3600)));
  let p5 = null;
  if (askUp != null && askDown != null && askUp + askDown > 0) p5 = askUp / (askUp + askDown);
  else if (askUp != null) p5 = askUp;
  else if (askDown != null) p5 = 1 - askDown;
  let side = null;
  const notes = [];
  if (p5 == null) notes.push("Falta el libro de 5 minutos.");
  else {
    if (p15 != null && Math.abs(p5 - p15) >= 0.12) notes.push("5m y 15m discrepan");
    if (p1h != null && Math.abs(p5 - p1h) >= 0.15) notes.push("5m y 1h discrepan");
    const anchor = p15 ?? p1h;
    if (anchor != null && p5 >= 0.5 && anchor < 0.42) side = "DOWN";
    else if (anchor != null && p5 < 0.5 && anchor > 0.58) side = "UP";
  }
  const twapSide = pTwap == null || askUp == null || askDown == null ? null : (sideIfEdge(pTwap, askUp, askDown, 0) || "WAIT");
  await sql(
    `INSERT INTO shadow_log(window_start, captured_at, p_twap, twap_side, cross_note, cross_side)
     VALUES ($1,$2,$3,$4,$5,$6)
     ON CONFLICT (window_start) DO UPDATE SET
       p_twap=COALESCE(shadow_log.p_twap, $3),
       twap_side=COALESCE(shadow_log.twap_side, $4),
       cross_note=$5,
       cross_side=$6`,
    [start, nowIso(), pTwap, twapSide, notes.join("; ") || "Los horizontes no muestran una discrepancia grande.", side],
  );
}

async function modelSummary() {
  try {
    const rows = await sql(
      `SELECT f.window_start, f.p_learned, f.p_market, f.ask_up, f.ask_down, f.outcome, f.predicted_at, f.learned_at, w.decision, w.shadow_side
       FROM model_forecast f LEFT JOIN window_log w ON w.window_start=f.window_start
       ORDER BY f.window_start ASC`,
    );
    const state = await sql("SELECT windows_learned, updated_at FROM model_state WHERE id=1");
    const stats = evaluate(rows);
    stats.updatedAt = state[0]?.updated_at || null;
    if (state[0]) stats.windowsLearned = Number(state[0].windows_learned);
    try {
      const meta = JSON.parse(await readFile(new URL("../model/pretrained.json", import.meta.url), "utf8"));
      stats.modelVersion = meta.algorithmVersion || null;
      stats.modelHash = meta.sha256 || null;
    } catch {
      stats.modelVersion = null;
      stats.modelHash = null;
    }
    const current = rows.length ? rows[rows.length - 1] : null;
    stats.pLearned = current ? Number(current.p_learned) : null;
    stats.pMarket = current?.p_market == null ? null : Number(current.p_market);
    const lock = await sql("SELECT decision, locked FROM window_log ORDER BY window_start DESC LIMIT 1");
    stats.side = lock[0] && Number(lock[0].locked) === 1 && (lock[0].decision === "UP" || lock[0].decision === "DOWN") ? lock[0].decision : null;
    return stats;
  } catch {
    return evaluate([]);
  }
}

async function syncLearner() {
  const stateRows = await sql("SELECT weights, windows_learned FROM model_state WHERE id=1");
  let weights = parseWeights(stateRows[0]?.weights);
  let seen = stateRows[0] ? Number(stateRows[0].windows_learned) : 0;
  const rows = await sql(
    `SELECT window_start, recorded_at, strike, price_to_beat, spot, p_up, ask_up, ask_down,
            bid_up, bid_down, spread_up, outcome, decision, locked, confidence, decision_elapsed, live_price, final_price, features, missed
     FROM window_log WHERE COALESCE(missed, 0)=0 ORDER BY window_start ASC`,
  );
  let changed = false;
  for (const row of rows) {
    if (Number(row.locked) !== 1) continue;
    const existing = await sql("SELECT learned_at, features FROM model_forecast WHERE window_start=$1", [row.window_start]);
    let forecast = existing[0];
    if (!forecast) {
      if (row.p_up == null) continue;
      let feats = features(row);
      try {
        const stored = JSON.parse(row.features || "null");
        if (Array.isArray(stored) && stored.length === 4) feats = stored;
      } catch { /* use computed features */ }
      await sql(
        `INSERT INTO model_forecast(window_start, predicted_at, p_learned, p_market, features, ask_up, ask_down, outcome, learned_at)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,NULL)
         ON CONFLICT (window_start) DO NOTHING`,
        [row.window_start, nowIso(), Number(row.p_up), marketProb(row), JSON.stringify(feats), row.ask_up, row.ask_down, row.outcome],
      );
      forecast = (await sql("SELECT learned_at, features FROM model_forecast WHERE window_start=$1", [row.window_start]))[0];
      changed = true;
    }
    if ((row.outcome === "UP" || row.outcome === "DOWN") && forecast && !forecast.learned_at) {
      const claimed = await sql(
        "UPDATE model_forecast SET outcome=$1, learned_at=$2 WHERE window_start=$3 AND learned_at IS NULL RETURNING window_start",
        [row.outcome, nowIso(), row.window_start],
      );
      if (!claimed.length) continue;
      let feats;
      try { feats = JSON.parse(forecast.features); } catch { feats = null; }
      if (!Array.isArray(feats) || feats.length !== 4) feats = features(row);
      const side = row.decision === "UP" || row.decision === "DOWN" ? row.decision : "ABSTENERSE";
      const report = postmortem({
        side,
        outcome: row.outcome,
        pUp: row.p_up == null ? null : Number(row.p_up),
        pMarket: marketProb(row),
        confidence: row.confidence == null ? null : Number(row.confidence),
        decisionAt: row.recorded_at,
        elapsed: row.decision_elapsed == null ? null : Number(row.decision_elapsed),
        priceToBeat: row.price_to_beat == null ? null : Number(row.price_to_beat),
        livePrice: row.live_price == null ? asFloat(row.spot) : Number(row.live_price),
        finalPrice: row.final_price == null ? null : Number(row.final_price),
        askUp: asFloat(row.ask_up),
        askDown: asFloat(row.ask_down),
        weights,
        feats,
        pnl: lockedPnl(side, row.outcome, asFloat(row.ask_up), asFloat(row.ask_down), feeCost),
      });
      await sql(
        `INSERT INTO window_postmortem(window_start, created_at, verdict, why, payload)
         VALUES ($1,$2,$3,$4,$5) ON CONFLICT (window_start) DO NOTHING`,
        [row.window_start, nowIso(), report.verdict, report.why, JSON.stringify(report)],
      );
      changed = true;
    } else if (row.outcome && forecast && !forecast.outcome) {
      await sql("UPDATE model_forecast SET outcome=$1 WHERE window_start=$2 AND outcome IS NULL", [row.outcome, row.window_start]);
    }
  }
  const missing = await sql(
    `SELECT w.*, f.p_learned, f.p_market, f.features AS forecast_features
     FROM window_log w
     LEFT JOIN model_forecast f ON f.window_start=w.window_start
     LEFT JOIN window_postmortem p ON p.window_start=w.window_start
     WHERE w.locked=1 AND w.outcome IN ('UP','DOWN') AND p.window_start IS NULL`,
  );
  for (const row of missing) {
    let feats;
    try { feats = JSON.parse(row.features || row.forecast_features || "[]"); } catch { feats = null; }
    if (!Array.isArray(feats) || feats.length !== 4) feats = features(row);
    const side = row.decision === "UP" || row.decision === "DOWN" ? row.decision : "ABSTENERSE";
    const report = postmortem({
      side,
      outcome: row.outcome,
      pUp: row.p_learned == null ? asFloat(row.p_up) : Number(row.p_learned),
      pMarket: row.p_market == null ? marketProb(row) : Number(row.p_market),
      confidence: asFloat(row.confidence),
      decisionAt: row.recorded_at,
      elapsed: asFloat(row.decision_elapsed),
      priceToBeat: asFloat(row.price_to_beat),
      livePrice: row.live_price == null ? asFloat(row.spot) : Number(row.live_price),
      finalPrice: asFloat(row.final_price),
      askUp: asFloat(row.ask_up),
      askDown: asFloat(row.ask_down),
      weights,
      feats,
      pnl: lockedPnl(side, row.outcome, asFloat(row.ask_up), asFloat(row.ask_down), feeCost),
    });
    await sql(
      `INSERT INTO window_postmortem(window_start, created_at, verdict, why, payload)
       VALUES ($1,$2,$3,$4,$5) ON CONFLICT (window_start) DO NOTHING`,
      [row.window_start, nowIso(), report.verdict, report.why, JSON.stringify(report)],
    );
    changed = true;
  }
  if (!stateRows.length) {
    await sql(
      `INSERT INTO model_state(id, weights, windows_learned, updated_at) VALUES (1,$1,$2,$3)
       ON CONFLICT (id) DO UPDATE SET weights=$1, windows_learned=$2, updated_at=$3`,
      [JSON.stringify(weights), seen, nowIso()],
    );
  }
  await refreshTiming();
  try { await maybeLearnCycle(); } catch (error) { console.error("learn cycle", error); }
}

async function lastLearnCycle() {
  try {
    const rows = await sql("SELECT payload FROM learn_cycle ORDER BY id DESC LIMIT 1");
    if (!rows[0]) return null;
    const payload = typeof rows[0].payload === "string" ? JSON.parse(rows[0].payload) : rows[0].payload;
    return payload && typeof payload === "object" ? payload : null;
  } catch {
    return null;
  }
}

async function maybeLearnCycle() {
  const rows = await sql(
    `SELECT w.window_start, w.recorded_at, w.strike, w.price_to_beat, w.spot, w.live_price, w.final_price,
            w.p_up, w.ask_up, w.ask_down, w.bid_up, w.bid_down, w.spread_up, w.outcome, w.decision, w.confidence, w.features, w.missed,
            p.verdict, p.why
     FROM window_log w
     LEFT JOIN window_postmortem p ON p.window_start=w.window_start
     WHERE w.outcome IN ('UP','DOWN')
     ORDER BY w.window_start ASC`,
  );
  if (!rows.length) return null;
  const state = await sql("SELECT analyzed_through, first_cycle_done FROM learn_state WHERE id=1");
  const model = await sql("SELECT weights, windows_learned, low_conviction_blend FROM model_state WHERE id=1");
  const first = !state[0] || Number(state[0].first_cycle_done) === 0;
  const analyzed = state[0]?.analyzed_through == null ? 0 : Number(state[0].analyzed_through);
  const fresh = rows.filter((row) => Number(row.window_start) > analyzed);
  if (!first && fresh.length < BATCH) return null;
  const weights = parseWeights(model[0]?.weights);
  const seen = model[0] ? Number(model[0].windows_learned) : 0;
  const blend = Boolean(Number(model[0]?.low_conviction_blend));
  const holdout = await loadHoldout();
  const result = runCycle({ weights, seen, liveRows: rows, holdoutRows: holdout, first, blend });
  if (!first) {
    result.windowsAnalyzed = fresh.length;
    result.analysis = analyze(fresh, weights);
  }
  const stored = { ...result };
  delete stored.weights;
  delete stored.candidateWeights;
  delete stored.previousWeights;
  const through = Math.max(...rows.map((row) => Number(row.window_start)));
  const inserted = await sql(
    `INSERT INTO learn_cycle(created_at, windows_analyzed, accepted, reason, payload)
     VALUES ($1,$2,$3,$4,$5) RETURNING id`,
    [result.at, result.windowsAnalyzed, result.accepted ? 1 : 0, result.reason, JSON.stringify(stored)],
  );
  const version = await sql(
    `INSERT INTO model_version(created_at, weights, windows_learned, accepted, cycle_id, low_conviction_blend)
     VALUES ($1,$2,$3,$4,$5,$6) RETURNING id`,
    [result.at, JSON.stringify(result.candidateWeights), result.candidateSeen, result.accepted ? 1 : 0, inserted[0]?.id ?? null, result.candidateBlend ? 1 : 0],
  );
  if (result.accepted) {
    await sql(
      `INSERT INTO model_state(id, weights, windows_learned, updated_at, low_conviction_blend) VALUES (1,$1,$2,$3,$4)
       ON CONFLICT (id) DO UPDATE SET weights=$1, windows_learned=$2, updated_at=$3, low_conviction_blend=$4`,
      [JSON.stringify(result.weights), result.seen, nowIso(), result.blend ? 1 : 0],
    );
  }
  await sql(
    `INSERT INTO learn_state(id, analyzed_through, first_cycle_done, active_version) VALUES (1,$1,1,$2)
     ON CONFLICT (id) DO UPDATE SET analyzed_through=$1, first_cycle_done=1,
       active_version=CASE WHEN $3 THEN $2 ELSE learn_state.active_version END`,
    [through, result.accepted ? version[0]?.id ?? null : null, result.accepted],
  );
  for (const row of (first ? rows : fresh)) {
    if (!Number(row.missed)) continue;
    const why = `Ventana cerrada sin decisión. Resultado ${row.outcome}.`;
    await sql(
      `INSERT INTO window_postmortem(window_start, created_at, verdict, why, payload)
       VALUES ($1,$2,$3,$4,$5) ON CONFLICT (window_start) DO NOTHING`,
      [row.window_start, nowIso(), "abstain-miss", why, JSON.stringify({ verdict: "abstain-miss", why, missed: true })],
    );
  }
  return stored;
}

async function refreshTiming() {
  const resolved = await sql("SELECT window_start, outcome FROM window_log WHERE outcome IN ('UP','DOWN') AND COALESCE(missed, 0)=0 ORDER BY window_start ASC");
  const samples = [];
  for (const row of resolved) {
    const ticks = await sql("SELECT elapsed, side, shadow_side, ask_up, ask_down, p_up FROM window_tick WHERE window_start=$1 ORDER BY elapsed ASC", [row.window_start]);
    if (!ticks.length) continue;
    samples.push({
      outcome: row.outcome,
      ticks: ticks.map((tick) => {
        const shadow = tick.shadow_side === "UP" || tick.shadow_side === "DOWN" || tick.shadow_side === "ABSTENERSE"
          ? tick.shadow_side
          : (sideIfEdge(asFloat(tick.p_up), asFloat(tick.ask_up), asFloat(tick.ask_down), 0) || "ABSTENERSE");
        return {
          elapsed: Number(tick.elapsed),
          side: shadow,
          shadow,
          pnl: lockedPnl(shadow, row.outcome, asFloat(tick.ask_up), asFloat(tick.ask_down), feeCost),
        };
      }),
    });
  }
  const choice = chooseTiming(samples);
  await sql(
    `INSERT INTO timing_state(id, commit_second, samples, reason, updated_at) VALUES (1,$1,$2,$3,$4)
     ON CONFLICT (id) DO UPDATE SET commit_second=$1, samples=$2, reason=$3, updated_at=$4`,
    [choice.commitSecond, choice.samples || 0, choice.reason, nowIso()],
  );
}

async function deskSnapshot() {
  const barrier = await barrierSnapshot();
  const start = barrier.windowStart;
  let market = { found: false };
  try { market = await polymarketEvent("btc-updown-5m-" + start); } catch { market = { found: false }; }
  const board = await decisionBoard();
  const counted = await sql("SELECT COUNT(*)::int AS n FROM window_log");
  const check = barrier.priceCheck || {};
  return {
    version: VERSION,
    windowStart: start,
    elapsed: board.elapsed,
    secondsLeft: Math.max(0, 300 - Number(board.elapsed || 0)),
    livePrice: barrier.livePrice,
    priceToBeat: barrier.priceToBeat,
    priceMatch: Boolean(check.priceToBeatMatch && check.liveMatch),
    priceSource: "TWAP Chainlink de 60 s publicado por Polymarket",
    decision: board.decision || "WAIT",
    confidence: board.confidence,
    locked: board.locked,
    up: market.up || null,
    down: market.down || null,
    windows: counted[0]?.n || 0,
    missing: {
      priceToBeat: barrier.priceToBeat == null,
      livePrice: barrier.livePrice == null,
      asks: !(market.up && market.up.ask != null && market.down && market.down.ask != null),
    },
  };
}

async function decisionBoard() {
  const cycle = await lastLearnCycle();
  const start = Math.floor(Date.now() / 1000);
  const windowStart = start - (start % 300);
  const current = await sql(
    `SELECT window_start, recorded_at, decision, locked, decision_elapsed, confidence, early_lock, price_to_beat, live_price, spot, strike, ask_up, ask_down
     FROM window_log WHERE window_start=$1`,
    [windowStart],
  );
  const posts = await sql(
    `SELECT p.window_start, p.verdict, p.why, p.payload, w.decision, w.confidence, w.recorded_at, w.decision_elapsed,
            w.price_to_beat, w.live_price, w.spot, w.strike, w.final_price, w.outcome, w.ask_up, w.ask_down
     FROM window_postmortem p JOIN window_log w ON w.window_start=p.window_start
     ORDER BY p.window_start DESC LIMIT 40`,
  );
  const timing = await sql("SELECT commit_second, samples, reason, updated_at FROM timing_state WHERE id=1");
  const history = [];
  const parsed = [];
  for (const row of posts) {
    let payload = {};
    try { payload = JSON.parse(row.payload); } catch { payload = {}; }
    history.push({
      windowStart: Number(row.window_start),
      decision: row.decision,
      confidence: row.confidence == null ? null : Number(row.confidence),
      decisionAt: row.recorded_at,
      elapsed: row.decision_elapsed == null ? null : Number(row.decision_elapsed),
      earlyLock: row.decision_elapsed != null && Number(row.decision_elapsed) < DEADLINE_S,
      priceToBeat: row.price_to_beat == null ? (row.strike == null ? null : Number(row.strike)) : Number(row.price_to_beat),
      livePrice: row.live_price == null ? (row.spot == null ? null : Number(row.spot)) : Number(row.live_price),
      finalPrice: row.final_price == null ? null : Number(row.final_price),
      outcome: row.outcome,
      verdict: row.verdict,
      why: row.why,
      askUp: row.ask_up == null ? null : Number(row.ask_up),
      askDown: row.ask_down == null ? null : Number(row.ask_down),
    });
    parsed.push(payload.verdict ? payload : history[history.length - 1]);
  }
  const row = current[0];
  const locked = Boolean(row && Number(row.locked) === 1);
  const elapsedNow = start - windowStart;
  let reading = elapsedNow < DEADLINE_S ? "WAIT" : "sin dato";
  let confidence = null;
  if (locked && elapsedNow < WINDOW_S && (row.decision === "UP" || row.decision === "DOWN")) {
    reading = row.decision;
    confidence = row.confidence == null ? null : Number(row.confidence);
  }
  return {
    windowStart,
    elapsed: elapsedNow,
    deadline: DEADLINE_S,
    commitSecond: Math.max(DEADLINE_S, timing[0] ? Number(timing[0].commit_second) : DEFAULT_COMMIT_S),
    locked,
    decision: reading,
    decisionAt: row?.recorded_at || null,
    decisionElapsed: row?.decision_elapsed == null ? null : Number(row.decision_elapsed),
    earlyLock: Boolean(locked && row?.decision_elapsed != null && Number(row.decision_elapsed) < DEADLINE_S),
    confidence,
    priceToBeat: row?.price_to_beat == null ? (row?.strike == null ? null : Number(row.strike)) : Number(row.price_to_beat),
    livePrice: row?.live_price == null ? (row?.spot == null ? null : Number(row.spot)) : Number(row.live_price),
    askUp: row?.ask_up == null ? null : Number(row.ask_up),
    askDown: row?.ask_down == null ? null : Number(row.ask_down),
    pending: !locked,
    history,
    lessons: lessons(parsed),
    timing: timing[0] ? { commitSecond: Number(timing[0].commit_second), samples: Number(timing[0].samples), reason: timing[0].reason, updatedAt: timing[0].updated_at } : { commitSecond: DEFAULT_COMMIT_S, reason: "Sin ajuste todavía." },
    learnCycle: cycle,
    learnLine: cycleLine(cycle),
  };
}

function bucketLabel(pUp) {
  const edge = Math.min(9, Math.max(0, Math.floor(pUp * 10)));
  return `${edge * 10}-${edge * 10 + 10}%`;
}

async function pretrainedWindowBase() {
  const candidates = [
    join(process.cwd(), "model", "pretrained.json"),
    new URL("../model/pretrained.json", import.meta.url),
  ];
  for (const target of candidates) {
    try {
      const payload = JSON.parse(await readFile(target, "utf8"));
      const base = Number(payload?.windowsUsed || payload?.windowsLearned);
      const through = Number(payload?.trainedThrough);
      if (Number.isFinite(base) && base > 0 && Number.isFinite(through) && through > 0) {
        return { base, through };
      }
    } catch {
      // Next may bundle the module away from the JSON; try the project path next.
    }
  }
  return { base: WINDOWS_BASE, through: TRAINED_THROUGH };
}

async function windowsSinceBase(through) {
  const rows = await sql(
    `SELECT COUNT(*) AS n FROM window_log
     WHERE COALESCE(missed, 0)=0 AND window_start > $1 AND outcome IN ('UP', 'DOWN')`,
    [through],
  );
  return Number(rows[0]?.n || 0);
}

export async function paperSummary() {
  const rows = await sql(
    `SELECT window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down, bid_up, bid_down,
            spread_up, candidate, decision, outcome, resolved_at, resolution_source, price_to_beat, final_price,
            decision_elapsed, early_lock
     FROM window_log WHERE COALESCE(missed, 0)=0 ORDER BY window_start DESC`,
  );
  const resolved = rows.filter((row) => row.outcome);
  let hits = 0, brier = 0, n = 0, brierN = 0, pnl = 0, bets = 0, spreadPaid = 0;
  let earlyHits = 0, earlyN = 0, minuteHits = 0, minuteN = 0;
  const buckets = {};
  for (const row of resolved) {
    const outcomeUp = row.outcome === "UP" ? 1 : 0;
    if ((row.decision === "UP" || row.decision === "DOWN") && (row.outcome === "UP" || row.outcome === "DOWN")) {
      n += 1;
      if (row.decision === row.outcome) hits += 1;
      const early = row.decision_elapsed != null && Number(row.decision_elapsed) < DEADLINE_S;
      if (early) {
        earlyN += 1;
        if (row.decision === row.outcome) earlyHits += 1;
      } else {
        minuteN += 1;
        if (row.decision === row.outcome) minuteHits += 1;
      }
    }
    if (row.p_up != null) {
      const pUp = Number(row.p_up);
      brier += (pUp - outcomeUp) ** 2;
      brierN += 1;
      const label = bucketLabel(pUp);
      buckets[label] ??= { n: 0, predicted: 0, up: 0 };
      buckets[label].n += 1;
      buckets[label].predicted += pUp;
      buckets[label].up += outcomeUp;
    }
    if (row.decision === "UP" || row.decision === "DOWN") {
      const ask = row.decision === "UP" ? asFloat(row.ask_up) : asFloat(row.ask_down);
      const bid = row.decision === "UP" ? asFloat(row.bid_up) : asFloat(row.bid_down);
      const cost = feeCost(ask);
      if (cost) {
        bets += 1;
        pnl += row.decision === row.outcome ? 1 - cost : -cost;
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
  const windowBase = await pretrainedWindowBase();
  const windowsSince = await windowsSinceBase(windowBase.through);
  return {
    windows: rows.slice(0, 40),
    resolved: resolved.length,
    recorded: rows.length,
    windowsBase: windowBase.base,
    windowsSince,
    windowsTotal: windowBase.base + windowsSince,
    targetWindows: 2000,
    remainingToTarget: Math.max(0, 2000 - resolved.length),
    directionHits: hits,
    directionN: n,
    hitRate: n ? hits / n : null,
    earlyHits,
    earlyN,
    minuteHits,
    minuteN,
    brier: brierN ? brier / brierN : null,
    paperBets: bets,
    paperPnlPerShare: bets ? pnl : null,
    spreadPaidPerShare: bets ? spreadPaid / bets : null,
    calibration,
    calibrated: false,
    csv: "/api/paper.csv",
    note: "Una decisión bloqueada por ventana. Si el lado es muy claro, puede bloquearse antes de 3:00; si no, se bloquea a los 3:00. El P&L usa solo esa decisión y el ask de ese momento, más la comisión de $0.01. No autoriza dinero real.",
    board: await decisionBoard().catch(() => null),
    firstWindow: resolved.length ? Number(resolved[resolved.length - 1].window_start) : null,
    lastWindow: resolved.length ? Number(resolved[0].window_start) : null,
    lastCronAt,
    cronRuns,
    model: await modelSummary(),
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
    earlyHits: summary.earlyHits,
    earlyN: summary.earlyN,
    minuteHits: summary.minuteHits,
    minuteN: summary.minuteN,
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

async function backfillShadow() {
  const rows = await sql(
    `SELECT w.window_start, w.ask_up, w.ask_down, w.shadow_side, w.outcome, f.p_learned
     FROM window_log w LEFT JOIN model_forecast f ON f.window_start=w.window_start
     ORDER BY w.window_start ASC`,
  );
  let seen = 0;
  for (const row of rows) {
    if (row.shadow_side !== "UP" && row.shadow_side !== "DOWN" && row.shadow_side !== "ABSTENERSE") {
      const shadow = sideIfEdge(asFloat(row.p_learned), asFloat(row.ask_up), asFloat(row.ask_down), seen) || "ABSTENERSE";
      await sql("UPDATE window_log SET shadow_side=$1 WHERE window_start=$2", [shadow, row.window_start]);
    }
    if ((row.outcome === "UP" || row.outcome === "DOWN") && row.p_learned != null) seen += 1;
  }
  const ticks = await sql(
    "SELECT window_start, elapsed, p_up, ask_up, ask_down, shadow_side FROM window_tick WHERE shadow_side IS NULL OR shadow_side NOT IN ('UP','DOWN','ABSTENERSE')",
  );
  for (const tick of ticks) {
    const shadow = sideIfEdge(asFloat(tick.p_up), asFloat(tick.ask_up), asFloat(tick.ask_down), 0) || "ABSTENERSE";
    await sql("UPDATE window_tick SET shadow_side=$1 WHERE window_start=$2 AND elapsed=$3", [shadow, tick.window_start, tick.elapsed]);
  }
}

async function clockLockOnce() {
  const snap = cache.lockSnap;
  if (!snap) return;
  const now = Date.now() / 1000;
  const start = Math.floor(now) - (Math.floor(now) % 300);
  if (Number(snap.start) !== start) return;
  const elapsed = clockElapsed(now, start);
  if (elapsed >= WINDOW_S) return;
  if (!(await claimCollectorLease())) return;
  const existing = await sql("SELECT window_start, locked, decision FROM window_log WHERE window_start=$1", [start]);
  const already = existing.length && Number(existing[0].locked) === 1 && (existing[0].decision === "UP" || existing[0].decision === "DOWN");
  const choice = nextLock(elapsed, already, snap.pUp, snap.live, snap.beat, snap.sigma, snap.market, snap.side, snap.confidence);
  if (!choice.side) return;
  const early = choice.early ? 1 : 0;
  if (existing.length) {
    await sql(
      `UPDATE window_log SET locked=1, decision=$2, candidate=$2, decision_elapsed=$3, confidence=$4,
         live_price=COALESCE(live_price, $5), price_to_beat=COALESCE(price_to_beat, $6), early_lock=$7
       WHERE window_start=$1 AND (locked=0 OR decision NOT IN ('UP','DOWN'))`,
      [start, choice.side, elapsed, choice.confidence, snap.live, snap.beat, early],
    );
  } else {
    await sql(
      `INSERT INTO window_log(window_start, recorded_at, strike_source, spot, candidate, decision, locked, decision_elapsed, confidence, live_price, price_to_beat, early_lock)
       VALUES ($1,$2,'polymarket',$3,$4,$4,1,$5,$6,$3,$7,$8)
       ON CONFLICT (window_start) DO NOTHING`,
      [start, nowIso(), snap.live, choice.side, elapsed, choice.confidence, snap.beat, early],
    );
  }
}

export function startPaperLoop() {
  if (cache.paperLoop) return;
  if (process.env.NEXT_PHASE === "phase-production-build" || process.env.npm_lifecycle_event === "build") return;
  cache.paperLoop = true;
  cache.paperBeat = Date.now();
  backfillShadow().catch(() => {});
  seedPretrained().catch(() => {});
  sql(`UPDATE shadow_log SET outcome=w.outcome FROM window_log w WHERE shadow_log.window_start=w.window_start AND shadow_log.outcome IS NULL AND w.outcome IN ('UP','DOWN')`).catch(() => {});
  const tick = async () => {
    if (cache.paperBusy) return;
    cache.paperBusy = true;
    const started = Date.now();
    try {
      await recordPaperWindow();
      await backfillMissedWindows();
      const start = Math.floor(Date.now() / 1000);
      await markPaperCron(start - (start % 300));
      await notifyMilestones(await paperStats());
      cache.paperBeat = Date.now();
      if (Date.now() - started > 12000) console.error("collector ciclo lento", Date.now() - started);
    } catch (error) {
      console.error("collector", error);
    } finally {
      cache.paperBusy = false;
    }
  };
  tick();
  cache.paperTimer = setInterval(() => {
    if (Date.now() - (cache.paperBeat || 0) > 45000) console.error("watchdog collector: sin latido");
    tick();
  }, 3_000);
  cache.lockClock = setInterval(() => { clockLockOnce().catch((error) => console.error("reloj de bloqueo", error)); }, 100);
  const armDeadline = () => {
    const now = Date.now();
    const startMs = Math.floor(now / 300000) * 300000;
    const wait = Math.max(0, startMs + DEADLINE_S * 1000 - now);
    cache.lockDeadline = setTimeout(() => {
      clockLockOnce().catch((error) => console.error("reloj de bloqueo", error));
      armDeadline();
    }, wait + 5);
  };
  armDeadline();
  const warmTwap = () => { refreshTwap().catch(() => {}); };
  warmTwap();
  cache.twapTimer = setInterval(warmTwap, 4000);
}

export async function paperCsv() {
  const rows = await sql("SELECT * FROM window_log ORDER BY window_start ASC");
  const header = ["window_start", "recorded_at", "strike", "strike_source", "price_to_beat", "final_price", "spot", "p_up", "bid_up", "ask_up", "bid_down", "ask_down", "spread_up", "candidate", "decision", "outcome", "resolution_source", "resolved_at", "locked", "decision_elapsed", "confidence", "live_price", "shadow_side", "early_lock"];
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
    if (request.method === "GET" && path === "/api/desk") {
      return Response.json(await deskSnapshot());
    }
    if (request.method === "GET" && path === "/api/health") {
      return Response.json({ ok: true, app: "5TC", version: VERSION, auth: "identity", time: nowIso() });
    }
    if (request.method === "GET" && path === "/api/background") {
      return Response.json({
        supported: false,
        platform: "web",
        enabled: false,
        note: "En la web solo funciona mientras la pestaña esté abierta.",
      });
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
