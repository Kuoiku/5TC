/* 5TC — BTC 5-minute Decision Desk
   Indicadores sobre velas cerradas. Sin precios simulados, órdenes ni claves.
   El score es un sesgo heurístico. La decisión de ejecución por defecto es abstenerse. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const API = '/api';
  const state = {
    rows: Object.create(null), ticker: null, price: null, priceAt: 0, restAt: 0,
    ws: null, wsGen: 0, wsState: 'connecting', wsRetry: 0, wsTimer: null, wsAt: 0,
    trades: [], book: null, futures: null, fear: null, polymarket: null,
    marketStart: 0, lastSignal: null, lastSnapshotAt: 0, clockOffsetMs: 0, clockSynced: false,
    newsAt: 0, newsBusy: false, refreshBusy: false, paperBusy: false, paperClockAt: 0, restTimer: null,
    twap: null, twapAt: 0, lastLive: null, lastLiveWindow: 0, lastBeat: null, lastBeatWindow: 0, twapRetry: null, geoblock: null, paper: null, depthAt: 0, futuresAt: 0,
    wsAttempt: 0, clob: null, clobGen: 0, clobState: 'off', clobAt: 0, clobTimer: null, clobAttempt: 0,
    clockStarted: false, clockWorker: null, clockSecond: '',
    backgroundOn: false, backgroundPlatform: 'web',
    flow: null, macroAt: 0, authMode: 'password',
    livePaint: false, polyPaint: false, tvStarted: false, newsTries: 0,
    polyBusy: null, polyBusyStart: 0, clobKey: ''
  };
  state.flow = FiveTC.createFlowWindow(300000);
  const remember = (key, value) => { try { localStorage.setItem('5tc-' + key, JSON.stringify({at: Date.now(), value})); } catch (_) {} };
  const recall = key => { try { const raw = localStorage.getItem('5tc-' + key); return raw ? JSON.parse(raw).value : null; } catch (_) { return null; } };
  const BINANCE_HOSTS = ['https://data-api.binance.vision', 'https://api.binance.com'];
  const money = (v, digits = 2) => Number.isFinite(v) ? '$' + v.toLocaleString('en-US', {minimumFractionDigits: digits, maximumFractionDigits: digits}) : 'sin dato';
  const compact = v => {
    if (!Number.isFinite(v)) return 'sin dato';
    const a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(2) + 'B';
    if (a >= 1e6) return (v / 1e6).toFixed(2) + 'M';
    if (a >= 1e3) return (v / 1e3).toFixed(2) + 'K';
    return v.toFixed(2);
  };
  const pct = v => Number.isFinite(v) ? (v > 0 ? '+' : '') + v.toFixed(2) + '%' : 'sin dato';
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const valid = v => Number.isFinite(v);
  const btcPrice = v => {
    if (v == null || v === '') return null;
    const n = typeof v === 'number' ? v : Number(v);
    return Number.isFinite(n) && n > 0 ? n : null;
  };
  const btcText = (v, digits = 2) => {
    const n = btcPrice(v);
    return n == null ? 'sin dato' : '$' + n.toLocaleString('en-US', {minimumFractionDigits: digits, maximumFractionDigits: digits});
  };
  const escapeHTML = s => String(s ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
  const safeHttpUrl = value => {
    try {
      const parsed = new URL(String(value || ''));
      return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : '';
    } catch (_) { return ''; }
  };
  const cents = v => valid(v) ? (v * 100).toFixed(1).replace(/\.0$/, '') + '¢' : 'sin dato';
  const centsTick = v => valid(v) ? (Math.round(v * 1000) / 10).toFixed(1) + '¢' : 'sin dato';

  async function fetchWithTimeout(url, timeout = 9000) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeout);
    try {
      const res = await fetch(url, {signal: ctl.signal, cache: 'no-store', headers: {'Accept': 'application/json'}});
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return await res.json();
    } finally { clearTimeout(timer); }
  }
  async function binance(path, timeout = 8000) {
    let lastError;
    for (const host of BINANCE_HOSTS) {
      try { return await fetchWithTimeout(host + path, timeout); }
      catch (e) { lastError = e; }
    }
    throw lastError || new Error('Binance no disponible');
  }
  function convertRows(raw) {
    if (!Array.isArray(raw)) throw new Error('Respuesta OHLCV no válida');
    const map = new Map();
    for (const r of raw) {
      if (!Array.isArray(r) || r.length < 6) continue;
      const row = [Number(r[0]) / 1000, Number(r[1]), Number(r[2]), Number(r[3]), Number(r[4]), Number(r[5])];
      if (row.every(Number.isFinite) && row[2] >= Math.max(row[1], row[4]) && row[3] <= Math.min(row[1], row[4]) && row[5] >= 0) map.set(row[0], row);
    }
    return [...map.values()].sort((a, b) => a[0] - b[0]);
  }
  function mergeRows(oldRows, newRows) {
    const m = new Map((oldRows || []).map(r => [r[0], r]));
    for (const r of newRows) m.set(r[0], r);
    return [...m.values()].sort((a, b) => a[0] - b[0]).slice(-1600);
  }
  function marketNowMs() { return Date.now() + state.clockOffsetMs; }
  function costaRicaDayStartMs(nowMs) {
    const shifted = new Date(nowMs - 6 * 3600 * 1000);
    return Date.UTC(shifted.getUTCFullYear(), shifted.getUTCMonth(), shifted.getUTCDate(), 6, 0, 0);
  }
  async function loadSessionMinutes() {
    const start = costaRicaDayStartMs(marketNowMs());
    const have = state.rows['1m'] || [];
    if (have.length && have[0][0] * 1000 <= start + 60000) return;
    let cursor = start;
    const stopAt = have.length ? have[0][0] * 1000 : marketNowMs();
    const collected = [];
    for (let page = 0; page < 3; page++) {
      const raw = await binance(`/api/v3/klines?symbol=BTCUSDT&interval=1m&startTime=${cursor}&limit=1000`);
      const rows = convertRows(raw);
      if (!rows.length) break;
      collected.push(...rows);
      const lastOpen = rows[rows.length - 1][0] * 1000;
      if (rows.length < 1000 || lastOpen >= stopAt - 60000 || lastOpen >= marketNowMs() - 60000) break;
      cursor = lastOpen + 60000;
    }
    if (collected.length) state.rows['1m'] = mergeRows(state.rows['1m'], collected);
  }
  async function loadKlines(interval, limit = 300) {
    const q = `?symbol=BTCUSDT&interval=${encodeURIComponent(interval)}&limit=${limit}`;
    const raw = await binance('/api/v3/klines' + q);
    const rows = convertRows(raw);
    if (rows.length < 2) throw new Error('Histórico insuficiente: ' + interval);
    state.rows[interval] = mergeRows(state.rows[interval], rows);
    return rows;
  }
  async function loadTicker() {
    const [ticker, book] = await Promise.all([
      binance('/api/v3/ticker/24hr?symbol=BTCUSDT'),
      binance('/api/v3/ticker/bookTicker?symbol=BTCUSDT')
    ]);
    state.ticker = ticker;
    state.restAt = Date.now();
    const last = Number(ticker.lastPrice);
    if (Number.isFinite(last)) { state.price = last; state.priceAt = Date.now(); }
    state.book = {...(state.book || {}), bestBid: Number(book.bidPrice), bestAsk: Number(book.askPrice), bidQty: Number(book.bidQty), askQty: Number(book.askQty)};
    renderTicker();
  }
  async function loadDepth() {
    const d = await binance('/api/v3/depth?symbol=BTCUSDT&limit=20');
    const bidUSD = (d.bids || []).slice(0, 10).reduce((s, x) => s + Number(x[0]) * Number(x[1]), 0);
    const askUSD = (d.asks || []).slice(0, 10).reduce((s, x) => s + Number(x[0]) * Number(x[1]), 0);
    const depth = bidUSD + askUSD;
    state.book = {...(state.book || {}), bidUSD, askUSD, imbalance: depth > 0 ? (bidUSD - askUSD) / depth : null};
    state.depthAt = Date.now();
    renderRangeAndFlow();
  }
  async function loadFutures() {
    const ctx = await fetchWithTimeout(API + '/futures', 10000);
    const premium = ctx.premium, oi = ctx.openInterest;
    const previous = state.futures;
    state.futures = {
      funding: Number(premium.lastFundingRate), mark: Number(premium.markPrice), index: Number(premium.indexPrice),
      oi: Number(oi.openInterest), prevOi: previous ? previous.oi : null, at: Date.now(), stale: !!ctx.stale
    };
    state.futuresAt = Date.now();
    remember('futures', ctx);
    renderFundamentals();
  }
  async function loadFear() {
    const d = await fetchWithTimeout(API + '/fng', 10000);
    const r = d?.data?.[0];
    if (!r || !Number.isFinite(Number(r.value))) throw new Error('Sentiment unavailable');
    state.fear = {value: Number(r.value), label: r.value_classification || 'N/A', timestamp: Number(r.timestamp) * 1000};
    remember('fear', state.fear);
    renderFundamentals();
  }
  async function syncServerClock() {
    try {
      const t = await binance('/api/v3/time', 6000);
      if (Number.isFinite(Number(t.serverTime))) {
        state.clockOffsetMs = Number(t.serverTime) - Date.now();
        state.clockSynced = true;
        return;
      }
    } catch (_) {}
    state.clockSynced = false;
  }

  function backoffMs(attempt) {
    const base = Math.min(30000, 1000 * Math.pow(2, Math.min(attempt, 5)));
    return base + Math.floor(Math.random() * 400);
  }
  function connectSocket() {
    const gen = ++state.wsGen;
    if (state.ws) {
      const old = state.ws;
      state.ws = null;
      old.onclose = null;
      old.onerror = null;
      old.onmessage = null;
      try { old.close(); } catch (_) {}
    }
    const streams = 'btcusdt@trade/btcusdt@kline_1m/btcusdt@kline_5m';
    const endpoints = [
      'wss://data-stream.binance.vision:443/stream?streams=' + streams,
      'wss://data-stream.binance.vision:9443/stream?streams=' + streams,
      'wss://stream.binance.com:443/stream?streams=' + streams,
      'wss://stream.binance.com:9443/stream?streams=' + streams
    ];
    const url = endpoints[state.wsAttempt % endpoints.length];
    state.wsState = 'connecting';
    renderConnection();
    let opened = false;
    const scheduleRetry = () => {
      if (gen !== state.wsGen) return;
      state.wsState = 'rest';
      renderConnection();
      state.wsAttempt += 1;
      clearTimeout(state.wsTimer);
      state.wsTimer = setTimeout(connectSocket, backoffMs(state.wsAttempt));
    };
    try {
      const ws = new WebSocket(url);
      state.ws = ws;
      const openWatch = setTimeout(() => { if (!opened && gen === state.wsGen) { try { ws.close(); } catch (_) {} } }, 8000);
      ws.onopen = () => {
        if (gen !== state.wsGen) return;
        opened = true; clearTimeout(openWatch); state.wsAttempt = 0; state.wsState = 'live'; renderConnection();
      };
      ws.onmessage = e => {
        if (gen !== state.wsGen) return;
        try {
          const envelope = JSON.parse(e.data), d = envelope.data || envelope;
          state.wsAt = Date.now(); state.priceAt = state.wsAt;
          if (d.e === 'trade') {
            const p = Number(d.p), q = Number(d.q);
            if (Number.isFinite(p)) state.price = p;
            if (Number.isFinite(q) && q > 0 && Number.isFinite(p)) {
              const trade = {t: Number(d.T || d.E || Date.now()), q, p, side: d.m ? 'sell' : 'buy'};
              state.trades.push(trade);
              state.flow.add(trade, Date.now());
              pruneTrades();
            }
            queueLivePaint();
          } else if (d.e === 'kline' && d.k) {
            const k = d.k, interval = k.i;
            if (interval === '1m' || interval === '5m') {
              const row = [Number(k.t) / 1000, Number(k.o), Number(k.h), Number(k.l), Number(k.c), Number(k.v)];
              if (row.every(Number.isFinite)) state.rows[interval] = mergeRows(state.rows[interval], [row]);
              if (k.x) { renderIndicators(); renderRangeAndFlow(); computeSignal(); }
            }
          }
          if (state.wsState !== 'live') { state.wsState = 'live'; renderConnection(); }
        } catch (_) {}
      };
      ws.onerror = () => { if (gen === state.wsGen) { state.wsState = 'rest'; renderConnection(); } };
      ws.onclose = () => { clearTimeout(openWatch); scheduleRetry(); };
    } catch (_) {
      scheduleRetry();
    }
  }
  function pruneTrades() {
    const cutoff = Date.now() - 300000;
    while (state.trades.length && state.trades[0].t < cutoff) state.trades.shift();
    if (state.trades.length > 4000) state.trades.splice(0, state.trades.length - 4000);
  }
  function emptyBook() { return {bids: new Map(), asks: new Map()}; }
  function applyLevels(side, levels, replace) {
    if (replace) side.clear();
    for (const level of levels || []) {
      const price = Number(level.price), size = Number(level.size);
      if (!Number.isFinite(price) || price <= 0) continue;
      if (!Number.isFinite(size) || size <= 0) side.delete(price);
      else side.set(price, size);
    }
  }
  function quoteFromMaps(book) {
    let bid = null, bidSize = null, ask = null, askSize = null;
    for (const [price, size] of book.bids) if (bid == null || price > bid) { bid = price; bidSize = size; }
    for (const [price, size] of book.asks) if (ask == null || price < ask) { ask = price; askSize = size; }
    return {bid, bidSize, ask, askSize};
  }
  function applyClobMessage(raw) {
    const payload = typeof raw === 'string' ? JSON.parse(raw) : raw;
    const rows = Array.isArray(payload) ? payload : [payload];
    const market = state.polymarket;
    if (!market || !market.found) return;
    const touched = new Set();
    for (const msg of rows) {
      if (!msg || typeof msg !== 'object') continue;
      const asset = String(msg.asset_id || '');
      const sideName = asset && asset === String(market.upToken) ? 'up' : asset && asset === String(market.downToken) ? 'down' : null;
      if (msg.bids || msg.asks) {
        const target = sideName || null;
        if (!target) continue;
        if (!state.clobBooks) state.clobBooks = {up: emptyBook(), down: emptyBook()};
        applyLevels(state.clobBooks[target].bids, msg.bids, true);
        applyLevels(state.clobBooks[target].asks, msg.asks, true);
      }
      for (const change of msg.price_changes || []) {
        const id = String(change.asset_id || '');
        const which = id === String(market.upToken) ? 'up' : id === String(market.downToken) ? 'down' : null;
        if (!which) continue;
        if (!state.clobBooks) state.clobBooks = {up: emptyBook(), down: emptyBook()};
        const book = state.clobBooks[which];
        const side = String(change.side || '').toUpperCase() === 'SELL' ? book.asks : book.bids;
        applyLevels(side, [{price: change.price, size: change.size}], false);
        if (change.best_bid != null || change.best_ask != null) {
          market[which] = {
            ...market[which],
            bid: change.best_bid != null ? Number(change.best_bid) : market[which]?.bid,
            ask: change.best_ask != null ? Number(change.best_ask) : market[which]?.ask
          };
          touched.add(which);
        } else {
          touched.add(which);
        }
      }
      if (sideName) touched.add(sideName);
    }
    if (state.clobBooks) {
      for (const side of touched) {
        if (!state.clobBooks[side]) continue;
        market[side] = {...market[side], ...quoteFromMaps(state.clobBooks[side])};
      }
    }
    state.clobAt = Date.now();
    market.fetchedAt = state.clobAt;
    market.bookSource = 'clob-ws';
    queuePolyPaint();
  }
  function queueLivePaint() {
    if (state.livePaint) return;
    state.livePaint = true;
    setTimeout(() => {
      state.livePaint = false;
      renderTicker();
      renderRangeAndFlow();
    }, 200);
  }
  function queuePolyPaint() {
    if (state.polyPaint) return;
    state.polyPaint = true;
    setTimeout(() => {
      state.polyPaint = false;
      renderPolymarket();
      renderDecision();
    }, 250);
  }
  function connectClob() {
    const market = state.polymarket;
    if (!market || !market.found || !market.upToken || !market.downToken) return;
    const key = String(market.upToken) + ':' + String(market.downToken);
    if (state.clobKey === key && (state.clobState === 'connecting' || state.clobState === 'live')) return;
    state.clobKey = key;
    const gen = ++state.clobGen;
    if (state.clob) {
      const old = state.clob;
      state.clob = null;
      old.onclose = null; old.onerror = null; old.onmessage = null;
      try { old.close(); } catch (_) {}
    }
    state.clobState = 'connecting';
    state.clobBooks = {up: emptyBook(), down: emptyBook()};
    let opened = false;
    const retry = () => {
      if (gen !== state.clobGen) return;
      state.clobState = 'rest';
      state.clobAttempt += 1;
      clearTimeout(state.clobTimer);
      state.clobTimer = setTimeout(connectClob, backoffMs(state.clobAttempt));
      renderPolymarket();
    };
    try {
      const ws = new WebSocket('wss://ws-subscriptions-clob.polymarket.com/ws/market');
      state.clob = ws;
      ws.onopen = () => {
        if (gen !== state.clobGen) return;
        opened = true;
        state.clobAttempt = 0;
        state.clobState = 'live';
        ws.send(JSON.stringify({assets_ids: [String(market.upToken), String(market.downToken)], type: 'market'}));
        renderPolymarket();
      };
      ws.onmessage = e => { if (gen === state.clobGen) { try { applyClobMessage(e.data); } catch (_) {} } };
      ws.onerror = () => { if (gen === state.clobGen) state.clobState = 'rest'; };
      ws.onclose = () => { if (gen === state.clobGen) retry(); };
    } catch (_) { retry(); }
  }

  function renderConnection() {
    const el = $('feedState'); if (!el) return;
    const fresh = state.priceAt > 0 && Date.now() - state.priceAt < 5000;
    const wsFresh = state.wsAt > 0 && Date.now() - state.wsAt < 5000;
    const mode = state.wsState === 'live' && wsFresh ? 'live' : (Date.now() - state.restAt < 15000 || fresh ? 'rest' : 'offline');
    el.className = 'feed-state ' + mode;
    el.querySelector('b').textContent = mode === 'live' ? 'LIVE STREAM' : mode === 'rest' ? 'REST FALLBACK' : 'OFFLINE';
    $('systemFooter').textContent = mode === 'live' ? 'WEBSOCKET ACTIVO · BINANCE SPOT' : mode === 'rest' ? 'REST ACTIVO · STREAM NO DISPONIBLE' : 'FUENTE DE MERCADO SIN CONEXIÓN';
    const polyLive = btcPrice(state.twap && state.twap.livePrice);
    const liveStale = !polyLive || !!(state.twap && state.twap.liveStale) || !state.twapAt || Date.now() - state.twapAt > 8000;
    $('priceSource').textContent = polyLive && !liveStale
      ? 'Polymarket · TWAP Chainlink 60 s. El spot de Binance queda aparte.'
      : (btcPrice(state.lastLive)
        ? 'Último TWAP de Polymarket · atrasado. El spot de Binance queda aparte.'
        : 'Sin TWAP público de Polymarket · no se muestra Binance como si fuera el precio de la página');
    const label = mode === 'live' ? 'LIVE STREAM' : mode === 'rest' ? 'REST FALLBACK' : 'OFFLINE';
    $('sideLiveText').textContent = mode === 'live' ? 'LIVE' : mode === 'rest' ? 'REST' : 'OFF';
    $('sideLive').className = 'side-live ' + mode;
    $('livePriceLabel').textContent = btcPrice(state.twap && state.twap.livePrice) && !(state.twap && state.twap.liveStale) ? '● POLYMARKET' : (btcPrice(state.lastLive) ? '● ATRASADO' : '● SIN TWAP');
    const clobLive = state.clobState === 'live' && state.clobAt && Date.now() - state.clobAt < 8000;
    $('polyConnection').textContent = !state.polymarket?.found ? '● NO DATA' : clobLive ? '● CLOB LIVE' : (state.polymarket.stale ? '● STALE' : '● REST FALLBACK');
  }
  function renderTicker() {
    const windowStart = Math.floor(marketNowMs() / 300000) * 300;
    const freshLive = btcPrice(state.twap && state.twap.livePrice);
    if (freshLive && !(state.twap && state.twap.liveStale)) {
      state.lastLive = freshLive;
      state.lastLiveWindow = windowStart;
    }
    const shownLive = freshLive || btcPrice(state.lastLive);
    $('btcPrice').textContent = shownLive ? btcText(shownLive, 2) : 'sin dato';
    paintWindowChange(shownLive, windowStart);
    if (state.ticker) {
      const c = Number(state.ticker.priceChangePercent);
      if ($('change24h')) {
        $('change24h').textContent = pct(c);
        $('change24h').className = c > 0 ? 'up' : c < 0 ? 'down' : '';
      }
      $('high24').textContent = money(Number(state.ticker.highPrice), 0);
      $('low24').textContent = money(Number(state.ticker.lowPrice), 0);
      $('vol24').textContent = compact(Number(state.ticker.quoteVolume));
      const bid = state.book?.bestBid, ask = state.book?.bestAsk;
      if (valid(bid) && valid(ask) && ask >= bid && bid > 0) {
        const spread = ask - bid, mid = (ask + bid) / 2, bps = spread / mid * 10000;
        $('spread').textContent = '$' + spread.toFixed(2) + ' · ' + bps.toFixed(2) + ' bps';
      }
      $('rangeLow').textContent = money(Number(state.ticker.lowPrice), 0);
      $('rangeHigh').textContent = money(Number(state.ticker.highPrice), 0);
    }
    $('priceUpdated').textContent = state.priceAt ? new Date(state.priceAt).toLocaleTimeString('es-CR', {timeZone: 'America/Costa_Rica', hour12: false}) + ' CST' : 'sin dato';
    renderConnection();
  }

  function shownBeatForWindow(windowStart) {
    const sameWindow = state.twap && Number(state.twap.windowStart) === windowStart;
    const freshBeat = sameWindow ? btcPrice(state.twap.priceToBeat || state.twap.strike) : null;
    if (freshBeat) {
      state.lastBeat = freshBeat;
      state.lastBeatWindow = windowStart;
    }
    return freshBeat || (state.lastBeatWindow === windowStart ? btcPrice(state.lastBeat) : null);
  }
  function paintWindowChange(shownLive, windowStart) {
    const node = $('priceChange');
    if (!node) return;
    const move = FiveTC.windowMovePct(shownLive, shownBeatForWindow(windowStart));
    if (move == null) {
      node.textContent = 'sin dato';
      node.className = 'change neutral';
      return;
    }
    node.textContent = pct(move);
    node.className = 'change ' + (move > 0 ? 'up' : move < 0 ? 'down' : 'neutral');
  }
  function percentLookback(price, rows, seconds, nowSec) {
    if (!valid(price) || !rows || rows.length < 2) return null;
    const closed = FiveTC.closedRows(rows, 60, nowSec);
    const threshold = nowSec - seconds;
    let ref = null;
    for (let i = closed.length - 1; i >= 0; i--) if (closed[i][0] <= threshold) { ref = closed[i]; break; }
    // Ventana completa: apertura de la vela del umbral, no su cierre (el cierre recorta 0–60 s).
    return ref && ref[1] > 0 ? (price / ref[1] - 1) * 100 : null;
  }
  function setReturn(id, v) {
    const el = $(id); el.textContent = pct(v); el.classList.toggle('up', v > 0); el.classList.toggle('down', v < 0);
  }
  function renderTimeframes() {
    const nowSec = marketNowMs() / 1000;
    const one = state.rows['1m'] || [];
    setReturn('ret24h', Number.isFinite(Number(state.ticker?.priceChangePercent)) ? Number(state.ticker.priceChangePercent) : null);
    setReturn('ret4h', percentLookback(state.price, one, 14400, nowSec));
    setReturn('ret1h', percentLookback(state.price, one, 3600, nowSec));
    setReturn('ret30m', percentLookback(state.price, one, 1800, nowSec));
    setReturn('ret15m', percentLookback(state.price, one, 900, nowSec));
    setReturn('ret10m', percentLookback(state.price, one, 600, nowSec));
    setReturn('ret5m', percentLookback(state.price, one, 300, nowSec));
  }

  function fitCanvas(canvas) {
    const rect = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    const w = Math.max(10, rect.width), h = Math.max(10, rect.height);
    const pw = Math.round(w * dpr), ph = Math.round(h * dpr);
    if (canvas.width !== pw || canvas.height !== ph) { canvas.width = pw; canvas.height = ph; }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return {ctx, w, h};
  }
  function drawLine(canvas, values, opts = {}) {
    if (!canvas) return;
    const fitted = fitCanvas(canvas), ctx = fitted.ctx, w = fitted.w, h = fitted.h;
    if (!values || values.filter(valid).length < 2) return;
    const pad = {l: 3, r: 3, t: 7, b: 7};
    const finite = values.filter(valid), min = opts.min ?? Math.min(...finite), max = opts.max ?? Math.max(...finite);
    const range = max - min || 1;
    if (opts.guides) {
      ctx.setLineDash([3, 4]); ctx.lineWidth = 1; ctx.strokeStyle = 'rgba(126,165,181,.25)';
      opts.guides.forEach(v => { const y = pad.t + (max - v) / range * (h - pad.t - pad.b); ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); });
      ctx.setLineDash([]);
    }
    const points = values.map((v, i) => ({x: pad.l + i / (values.length - 1) * (w - pad.l - pad.r), y: valid(v) ? pad.t + (max - v) / range * (h - pad.t - pad.b) : null}));
    ctx.beginPath(); let started = false;
    for (const p of points) { if (p.y == null) { started = false; continue; } if (!started) { ctx.moveTo(p.x, p.y); started = true; } else ctx.lineTo(p.x, p.y); }
    ctx.lineWidth = 1.7; ctx.strokeStyle = opts.color || '#4de3c3'; ctx.shadowBlur = 8; ctx.shadowColor = opts.color || '#4de3c3'; ctx.stroke(); ctx.shadowBlur = 0;
    if (opts.fill) { const p = points.filter(x => x.y != null); if (p.length) { ctx.lineTo(p[p.length - 1].x, h - pad.b); ctx.lineTo(p[0].x, h - pad.b); ctx.closePath(); ctx.fillStyle = opts.fill; ctx.fill(); } }
  }
  function drawVolume(canvas, rows) {
    if (!canvas) return;
    const fitted = fitCanvas(canvas), c = fitted.ctx, w = fitted.w, h = fitted.h;
    const a = (rows || []).slice(-38); if (a.length < 2) return; const max = Math.max(...a.map(r => r[5] || 0), 1), gap = 2, bw = (w - gap * (a.length - 1)) / a.length;
    a.forEach((r, i) => { const bh = (r[5] || 0) / max * (h - 8), up = r[4] >= r[1]; c.fillStyle = up ? 'rgba(58,224,157,.82)' : 'rgba(66,159,222,.76)'; c.fillRect(i * (bw + gap), h - bh, bw, bh); });
  }
  function drawMacd(canvas, hist, line, signal) {
    if (!canvas) return; const fitted = fitCanvas(canvas), c = fitted.ctx, w = fitted.w, h = fitted.h;
    const n = Math.min(42, hist.length), a = hist.slice(-n), l = line.slice(-n), s = signal.slice(-n), vals = [...a, ...l, ...s].filter(valid); if (vals.length < 3) return;
    const min = Math.min(...vals), max = Math.max(...vals), range = max - min || 1, y = v => 5 + (max - v) / range * (h - 10), zero = y(0), bw = w / n;
    c.strokeStyle = 'rgba(130,166,181,.3)'; c.beginPath(); c.moveTo(0, zero); c.lineTo(w, zero); c.stroke();
    a.forEach((v, i) => { if (!valid(v)) return; c.fillStyle = v >= 0 ? 'rgba(64,221,155,.8)' : 'rgba(255,83,127,.8)'; c.fillRect(i * bw + bw * .2, Math.min(y(v), zero), bw * .6, Math.max(1, Math.abs(zero - y(v)))); });
    [[l, '#51dff1'], [s, '#e7af67']].forEach(([arr, color]) => { c.beginPath(); let st = false; arr.forEach((v, i) => { if (!valid(v)) { st = false; return; } const x = i * bw + bw / 2, yy = y(v); if (!st) { c.moveTo(x, yy); st = true; } else c.lineTo(x, yy); }); c.lineWidth = 1.2; c.strokeStyle = color; c.stroke(); });
  }
  function drawBands(canvas, closes, upper, lower) {
    if (!canvas) return; const fitted = fitCanvas(canvas), c = fitted.ctx, w = fitted.w, h = fitted.h;
    const n = Math.min(52, closes.length), a = closes.slice(-n), u = upper.slice(-n), l = lower.slice(-n), vals = [...a, ...u, ...l].filter(valid); if (vals.length < 3) return;
    const min = Math.min(...vals), max = Math.max(...vals), rg = max - min || 1, y = v => 6 + (max - v) / rg * (h - 12), x = i => i / (n - 1) * w;
    c.beginPath(); u.forEach((v, i) => { if (!valid(v)) return; if (i === 0) c.moveTo(x(i), y(v)); else c.lineTo(x(i), y(v)); }); c.strokeStyle = '#e5ac67'; c.lineWidth = 1.1; c.stroke();
    c.beginPath(); l.forEach((v, i) => { if (!valid(v)) return; if (i === 0) c.moveTo(x(i), y(v)); else c.lineTo(x(i), y(v)); }); c.strokeStyle = '#a77bff'; c.lineWidth = 1.1; c.stroke();
    c.beginPath(); a.forEach((v, i) => { if (!valid(v)) return; if (i === 0) c.moveTo(x(i), y(v)); else c.lineTo(x(i), y(v)); }); c.strokeStyle = '#4fe2bd'; c.lineWidth = 1.6; c.stroke();
  }

  function renderIndicators() {
    const nowSec = marketNowMs() / 1000;
    const one = FiveTC.closedRows(state.rows['1m'] || [], 60, nowSec);
    const five = FiveTC.closedRows(state.rows['5m'] || [], 300, nowSec);
    const blanks = ['rsiValue', 'volumeValue', 'volumeNow', 'volumeAvg', 'macdValue', 'bbValue', 'bbUpper', 'bbLower', 'atrValue', 'atrPct', 'adxValue', 'vwapSide', 'vwapValue', 'vwapDistance', 'emaSignal', 'ema9', 'ema21', 'ema50'];
    if (one.length < 30 || five.length < 30) {
      blanks.forEach(id => { const el = $(id); if (el) el.textContent = 'sin dato'; });
      return;
    }
    const c1 = one.map(r => r[4]), c5 = five.map(r => r[4]);
    const rsiArr = rsi(c1, 14), rv = rsiArr[rsiArr.length - 1];
    const mac = macd(c1, 12, 26, 9), mh = mac.hist[mac.hist.length - 1], ml = mac.line[mac.line.length - 1];
    const bb = bollinger(c1, 20, 2), bu = bb.upper[bb.upper.length - 1], bl = bb.lower[bb.lower.length - 1];
    const atr5 = atr(five, 14), ad = adx(five, 14), adxV = ad ? ad.adx[ad.adx.length - 1] : null, diP = ad ? ad.plus[ad.plus.length - 1] : null, diM = ad ? ad.minus[ad.minus.length - 1] : null;
    const vwapArr = vwap(one, 'America/Costa_Rica'), vwapV = vwapArr ? vwapArr[vwapArr.length - 1] : null, price = state.price;
    const e9 = ema(c5, 9).at(-1), e21 = ema(c5, 21).at(-1), e50 = ema(c5, 50).at(-1);
    const vol = FiveTC.volumeConfirmation(five);
    const volNow = five.length ? five[five.length - 1][5] : null;
    const prior = five.slice(-21, -1);
    const volAvg = prior.length ? prior.reduce((s, r) => s + (r[5] || 0), 0) / prior.length : null;
    $('rsiValue').textContent = valid(rv) ? rv.toFixed(2) : 'sin dato';
    $('rsiValue').style.color = valid(rv) && rv >= 55 ? 'var(--green)' : valid(rv) && rv <= 45 ? 'var(--red)' : '';
    $('rsiHint').textContent = !valid(rv) ? '50 = neutro' : rv >= 55 ? 'apoya UP · no es reversión' : rv <= 45 ? 'apoya DOWN · no es reversión' : 'neutro en este modelo';
    drawLine($('rsiCanvas'), rsiArr.slice(-65), {min: 0, max: 100, guides: [30, 50, 70], color: '#55dcae', fill: 'rgba(50,190,149,.12)'});
    $('volumeValue').textContent = valid(volNow) ? compact(volNow) : 'sin dato';
    $('volumeNow').textContent = valid(volNow) ? compact(volNow) : 'sin dato';
    $('volumeAvg').textContent = valid(volAvg) ? compact(volAvg) : 'sin dato';
    drawVolume($('volumeCanvas'), five);
    $('macdValue').textContent = valid(mh) ? (mh > 0 ? '+' : '') + mh.toFixed(2) : 'sin dato';
    $('macdValue').style.color = valid(mh) && mh > 0 ? 'var(--green)' : valid(mh) && mh < 0 ? 'var(--red)' : '';
    $('macdSignal').textContent = 'Línea ' + (valid(ml) ? ml.toFixed(2) : 'sin dato');
    drawMacd($('macdCanvas'), mac.hist, mac.line, mac.signal);
    const bbPos = valid(price) && valid(bu) && valid(bl) && bu !== bl ? (price - bl) / (bu - bl) * 100 : null;
    $('bbValue').textContent = valid(bbPos) ? bbPos.toFixed(0) + '%' : 'sin dato';
    $('bbUpper').textContent = valid(bu) ? money(bu, 0) : 'sin dato';
    $('bbLower').textContent = valid(bl) ? money(bl, 0) : 'sin dato';
    drawBands($('bbCanvas'), c1.slice(-52), bb.upper.slice(-52), bb.lower.slice(-52));
    $('atrValue').textContent = valid(atr5) ? money(atr5, 0) : 'sin dato';
    const atrPct = valid(atr5) && valid(price) ? atr5 / price * 100 : null;
    $('atrPct').textContent = valid(atrPct) ? atrPct.toFixed(3) + '%' : 'sin dato';
    $('volatilityRegime').textContent = valid(atrPct) ? (atrPct > .22 ? 'ALTA' : atrPct < .08 ? 'BAJA' : 'NORMAL') : 'sin dato';
    $('adxValue').textContent = valid(adxV) ? adxV.toFixed(1) : 'sin dato';
    $('adxFill').style.width = valid(adxV) ? clamp(adxV, 0, 50) * 2 + '%' : '0%';
    $('diPlus').textContent = '+DI ' + (valid(diP) ? diP.toFixed(1) : 'sin dato');
    $('diMinus').textContent = '−DI ' + (valid(diM) ? diM.toFixed(1) : 'sin dato');
    $('vwapSide').textContent = valid(price) && valid(vwapV) ? (price >= vwapV ? 'ABOVE' : 'BELOW') : 'sin dato';
    $('vwapSide').style.color = valid(price) && valid(vwapV) ? (price >= vwapV ? 'var(--green)' : 'var(--red)') : '';
    $('vwapValue').textContent = valid(vwapV) ? money(vwapV, 0) : 'sin dato';
    $('vwapDistance').textContent = valid(vwapV) && valid(price) ? pct((price / vwapV - 1) * 100) : 'sin dato';
    $('emaSignal').textContent = valid(e9) && valid(e21) ? (e9 > e21 ? 'BULLISH' : 'BEARISH') : 'sin dato';
    $('ema9').textContent = valid(e9) ? money(e9, 0) : 'sin dato';
    $('ema21').textContent = valid(e21) ? money(e21, 0) : 'sin dato';
    $('ema50').textContent = valid(e50) ? money(e50, 0) : 'sin dato';
    const c15 = FiveTC.closedRows(state.rows['15m'] || [], 900, nowSec).map(r => r[4]);
    const t15 = c15.length >= 30 && valid(ema(c15, 9).at(-1)) && valid(ema(c15, 21).at(-1)) ? Math.sign(ema(c15, 9).at(-1) - ema(c15, 21).at(-1)) : 0;
    $('trend15m').textContent = '15m ' + (t15 > 0 ? 'UP' : t15 < 0 ? 'DOWN' : 'FLAT');
    $('trend15m').style.color = t15 > 0 ? 'var(--green)' : t15 < 0 ? 'var(--red)' : '';
    if (vol.volRatio != null && $('volumeAvg')) $('volumeAvg').title = 'Ratio última cerrada / media previa: ' + vol.volRatio.toFixed(2);
    renderTimeframes();
  }

  function computeSignal() {
    const nowSec = marketNowMs() / 1000;
    pruneTrades();
    const priceFresh = (state.priceAt > 0 && Date.now() - state.priceAt < 15000)
      || (state.restAt > 0 && Date.now() - state.restAt < 15000 && valid(state.price));
    const candleFresh = FiveTC.candleFresh(state.rows['1m'] || [], 60, nowSec, 90);
    const bookFresh = !state.depthAt || Date.now() - state.depthAt < 45000;
    const fresh = priceFresh && candleFresh;
    const book = bookFresh ? state.book : null;
    const result = FiveTC.computeBias({
      closed1m: FiveTC.closedRows(state.rows['1m'] || [], 60, nowSec),
      closed5m: FiveTC.closedRows(state.rows['5m'] || [], 300, nowSec),
      closed15m: FiveTC.closedRows(state.rows['15m'] || [], 900, nowSec),
      closed1h: FiveTC.closedRows(state.rows['1h'] || [], 3600, nowSec),
      flow: state.flow.snapshot(Date.now()),
      book,
      fresh
    });
    if (!priceFresh && result.blocked) result.reason = 'El precio tiene más de 5 segundos. La lectura técnica queda bloqueada.';
    else if (!candleFresh && result.blocked) result.reason = 'La última vela de 1 minuto tiene más de 90 segundos. La lectura técnica queda bloqueada.';
    state.lastSignal = result;
    paintSignal(result);
    renderDecision();
  }
  function paintDecisionCard(reading) {
    const action = reading && reading.action ? reading.action : 'WAIT';
    const tone = action === 'UP' ? 'up' : action === 'DOWN' ? 'down' : 'wait';
    if ($('signalWord')) $('signalWord').textContent = action;
    if ($('engineStatus')) $('engineStatus').textContent = action;
    if ($('signalCore')) $('signalCore').className = 'signal-core ' + tone;
    if ($('signalSubtitle')) {
      if ((action === 'UP' || action === 'DOWN') && valid(reading.confidence)) {
        $('signalSubtitle').textContent = 'CONFIANZA ' + (reading.confidence * 100).toFixed(1) + '%';
      } else if (action === 'UP' || action === 'DOWN') {
        $('signalSubtitle').textContent = 'CONFIANZA sin dato';
      } else if (action === 'WAIT') {
        $('signalSubtitle').textContent = 'ANTES DE 3:00';
      } else {
        $('signalSubtitle').textContent = 'SIN DECISIÓN BLOQUEADA';
      }
    }
    const earlyTag = earlyLockTag(reading);
    if ($('signalEarly')) {
      $('signalEarly').hidden = !earlyTag;
      $('signalEarly').textContent = earlyTag;
    }
  }
  function lockClock(second) {
    const value = Math.max(0, Math.trunc(Number(second)));
    return Math.floor(value / 60) + ':' + String(value % 60).padStart(2, '0');
  }
  function earlyLockTag(reading) {
    if (!reading || !reading.early || (reading.action !== 'UP' && reading.action !== 'DOWN') || reading.lockSecond == null) return '';
    return 'anticipada · ' + lockClock(reading.lockSecond);
  }
  function paintSignal(result) {
    const score = result.score;
    $('signalScore').textContent = valid(score) ? (score > 0 ? '+' : '') + score.toFixed(0) + ' / 100' : 'sin dato / 100';
    $('scoreFill').style.width = valid(score) ? Math.min(100, Math.abs(score)) + '%' : '0%';
    $('signalReason').textContent = String(result.reason || '')
      .replace(/\s*No es una probabilidad ni el precio de resolución\.?/g, '')
      .replace(/\s*Esto no es una probabilidad ni una orden\.?/g, '')
      .trim();
    $('signalTime').textContent = result.status || 'sin dato';
    const features = result.features || [];
    $('factorList').innerHTML = features.length
      ? features.map(f => {
          const value = Number(f.value);
          const weight = Number(f.weight);
          const cls = value > 0.05 ? 'up' : value < -0.05 ? 'down' : '';
          return `<div class="factor-row ${cls}"><span>${escapeHTML(f.name)}</span><b>${value > 0 ? '+' : ''}${Number.isFinite(value) ? value.toFixed(2) : 'sin dato'}</b><small>×${Number.isFinite(weight) ? weight : 'sin dato'}</small></div>`;
        }).join('')
      : '<div class="factor-empty">Sin factores vigentes.</div>';
  }

  function renderRangeAndFlow() {
    const t = state.ticker, price = state.price;
    if (t && valid(price)) {
      const lo = Number(t.lowPrice), hi = Number(t.highPrice), pos = hi > lo ? clamp((price - lo) / (hi - lo) * 100, 0, 100) : null;
      $('rangePosition').textContent = valid(pos) ? pos.toFixed(1) + '%' : 'sin dato';
      $('rangeMarker').style.left = valid(pos) ? pos + '%' : '50%';
    }
    pruneTrades();
    const flow = state.flow.snapshot(Date.now());
    const bookAgeOk = state.depthAt && Date.now() - state.depthAt < 45000;
    const bookInfo = FiveTC.bookUnit(bookAgeOk ? state.book : null);
    $('buyFlow').textContent = flow.total > 0 ? compact(flow.buy) : 'sin dato';
    $('sellFlow').textContent = flow.total > 0 ? compact(flow.sell) : 'sin dato';
    const imb = bookAgeOk ? state.book?.imbalance : null;
    $('bookImbalance').textContent = valid(imb) ? (imb > 0 ? '+' : '') + (imb * 100).toFixed(1) + '%' : 'sin dato';
    $('bookImbalance').style.color = valid(imb) ? (imb > 0 ? 'var(--green)' : 'var(--red)') : '';
    $('flowNote').textContent = 'Binance Spot, no es el libro de Polymarket. '
      + (flow.votes ? 'El flujo vota.' : 'El flujo no vota: notional bajo el mínimo o cinta vacía.')
      + ' ' + (bookInfo.votes ? 'El libro vota.' : 'El libro no vota: sin profundidad suficiente.');
  }

  function renderFundamentals() {
    if (state.fear) {
      const f = state.fear;
      $('fearValue').textContent = f.value + '/100';
      $('fearLabel').textContent = f.label + ' · diario, no vota en 5m';
      $('fearValue').style.color = f.value < 25 ? 'var(--red)' : f.value > 75 ? 'var(--green)' : 'var(--cyan)';
    }
    if (state.futures) {
      const f = state.futures;
      $('fundingValue').textContent = valid(f.funding) ? (f.funding * 100).toFixed(4) + '%' : 'sin dato';
      $('fundingValue').style.color = valid(f.funding) ? (f.funding > 0 ? 'var(--amber)' : 'var(--green)') : '';
      $('fundingLabel').textContent = 'Contexto lento';
      $('oiValue').textContent = valid(f.oi) ? compact(f.oi) + ' BTC' : 'sin dato';
      if (valid(f.prevOi) && f.prevOi > 0 && valid(f.oi)) $('oiChange').textContent = 'Δ ' + pct((f.oi / f.prevOi - 1) * 100);
      else $('oiChange').textContent = 'Nivel';
      const indexBasis = valid(f.mark) && valid(f.index) && f.index > 0 ? (f.mark / f.index - 1) * 100 : null;
      const spotBasis = valid(f.mark) && valid(state.price) && state.price > 0 ? (f.mark / state.price - 1) * 100 : null;
      $('basisValue').textContent = valid(indexBasis) ? pct(indexBasis) : 'sin dato';
      $('basisValue').style.color = valid(indexBasis) ? (indexBasis > 0 ? 'var(--green)' : 'var(--red)') : '';
      $('basisLabel').textContent = 'Mark/index' + (valid(spotBasis) ? ' · vs spot ' + pct(spotBasis) : '');
      $('fundamentalUpdated').textContent = (f.stale ? 'Último dato válido ' : 'Actualizado ') + new Date(f.at).toLocaleTimeString('es-CR', {hour12: false});
    }
    const fear = state.fear, funding = state.futures?.funding;
    if (fear || valid(funding)) {
      let headline = 'Contexto lento, separado de la ventana de 5 minutos';
      if (fear?.value <= 25) headline = 'Miedo extremo diario';
      else if (fear?.value >= 75) headline = 'Codicia diaria elevada';
      $('fundamentalHeadline').textContent = headline;
      const parts = [];
      if (fear) parts.push(`Fear & Greed ${fear.value}/100 (${fear.label}), índice diario.`);
      if (valid(funding)) parts.push(`Funding ${(funding * 100).toFixed(4)}%. ${funding > 0 ? 'Largos pagan a cortos.' : 'Cortos pagan a largos.'}`);
      parts.push('El interés abierto es un nivel de contratos.');
      $('fundamentalText').textContent = parts.join(' ');
    }
  }

  function parseTime(s) { return FiveTC.parseGdeltDate(s); }
  async function loadNews(force = false) {
    if (state.newsBusy || (!force && Date.now() - state.newsAt < 300000)) return;
    state.newsBusy = true; $('newsStatus').textContent = 'ACTUALIZANDO';
    try {
      const data = await fetchWithTimeout(API + '/news', 8000), articles = (data.articles || []).slice(0, 10);
      if (data.pending && !articles.length && state.newsTries < 4) {
        state.newsTries += 1;
        state.newsBusy = false;
        setTimeout(() => loadNews(true), 2500);
        return;
      }
      state.newsTries = 0;
      $('newsList').innerHTML = articles.map(a => {
        const when = parseTime(a.seendate) || Date.parse(a.published || '') || null;
        const date = when ? new Date(when).toLocaleString('es-CR', {timeZone: 'America/Costa_Rica', month: 'short', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false}) : 'fecha no disponible';
        const href = safeHttpUrl(a.url);
        const title = escapeHTML(a.title || 'Titular sin título');
        const link = href ? `<a href="${escapeHTML(href)}" target="_blank" rel="noopener noreferrer">${title}</a>` : `<span>${title}</span>`;
        return `<article class="news-item">${link}<div class="news-meta"><span class="news-tag">${escapeHTML(a.domain || 'fuente externa')}</span><span>DETECTADA ${escapeHTML(date)}</span>${a.sourcecountry ? `<span>${escapeHTML(a.sourcecountry)}</span>` : ''}</div></article>`;
      }).join('');
      if (!articles.length) {
        $('newsList').innerHTML = '<div class="empty-state">' + escapeHTML(data.note || 'Sin titulares ahora. No se inventan noticias.') + '</div>';
        $('newsStatus').textContent = data.backoff || data.stale ? 'GDELT · EN ESPERA' : 'GDELT · SIN TITULARES';
      } else {
        $('newsStatus').textContent = (data.backoff || data.stale ? 'GDELT · ÚLTIMO VÁLIDO · ' : 'GDELT · ') + articles.length + ' ARTÍCULOS';
      }
      state.newsAt = Date.now();
    } catch (_) {
      $('newsStatus').textContent = 'SIN CONEXIÓN';
      $('newsList').innerHTML = '<div class="empty-state">Noticias no disponibles. No se inventan titulares.</div>';
    } finally { state.newsBusy = false; }
  }
  async function loadMacro() {
    if (Date.now() - state.macroAt < 300000) return;
    try {
      const data = await fetchWithTimeout(API + '/macro', 12000);
      const events = data.events || [];
      $('macroStatus').textContent = data.source ? (data.stale || data.backoff ? 'ÚLTIMO VÁLIDO' : 'XOOMAR') : 'SIN FUENTE';
      $('macroList').innerHTML = events.length ? events.slice(0, 8).map(ev => {
        const when = ev.scheduledAt ? new Date(ev.scheduledAt).toLocaleString('es-CR', {timeZone: 'America/Costa_Rica', hour12: false}) : 'sin dato';
        const figure = ev.actual ? 'actual ' + ev.actual : (ev.previous ? 'previo ' + ev.previous : 'sin cifra todavía');
        return `<div class="macro-item"><b>${escapeHTML(ev.name)}</b><small>${escapeHTML(when)} · ${escapeHTML(ev.importance || '')} · ${escapeHTML(figure)}</small></div>`;
      }).join('') : '<div class="empty-state">' + escapeHTML(data.note || 'Sin eventos. No se inventa un calendario.') + '</div>';
      state.macroAt = Date.now();
    } catch (_) {
      $('macroStatus').textContent = 'SIN CONEXIÓN';
      $('macroList').innerHTML = '<div class="empty-state">Calendario no disponible. No se inventan eventos.</div>';
    }
  }

  async function loadPolymarket(startMs, force = false) {
    const start = FiveTC.windowStartSec(startMs);
    if (start == null) return;
    if (!force && state.polymarket?.start === start && state.polymarket.found) return;
    if (state.polyBusy && state.polyBusyStart === start) return state.polyBusy;
    const changed = state.polymarket?.start !== start;
    state.polyBusyStart = start;
    state.polyBusy = loadPolymarketNow(start, changed).finally(() => {
      if (state.polyBusyStart === start) { state.polyBusy = null; state.polyBusyStart = 0; }
    });
    return state.polyBusy;
  }
  async function loadPolymarketNow(start, changed) {
    if (changed) $('polyTitle').textContent = 'Consultando mercado BTC 5m…';
    try {
      const data = await fetchWithTimeout(API + '/polymarket?slug=btc-updown-5m-' + start, 10000);
      const keepLive = state.clobState === 'live' && state.clobAt && Date.now() - state.clobAt < 4000 && state.polymarket?.start === start;
      state.polymarket = keepLive
        ? {...data, up: state.polymarket.up, down: state.polymarket.down, start, fetchedAt: state.clobAt, error: null, bookSource: 'clob-ws'}
        : {...data, start, fetchedAt: data.stale ? Date.now() - 16000 : Date.now(), error: null, bookSource: 'rest'};
      if (changed || state.clobState !== 'live') connectClob();
    } catch (e) {
      if (state.polymarket?.start === start && state.polymarket.found) {
        state.polymarket = {...state.polymarket, refreshError: e.message};
      } else {
        state.polymarket = {start, error: e.message, fetchedAt: Date.now(), found: false};
      }
    }
    renderPolymarket();
    renderDecision();
  }
  function renderPolymarket() {
    const p = state.polymarket;
    const slug = (p && p.slug) || FiveTC.polymarketSlug(marketNowMs()) || 'sin dato';
    $('polySlug').textContent = slug + (state.clockSynced ? ' · inicio Unix, múltiplo de 300s' : ' · reloj local, el slug puede desalinearse');
    if (!p || p.error || !p.found) {
      $('polyTitle').textContent = 'Mercado no disponible para esta ventana.';
      $('polyUp').textContent = 'sin dato'; $('polyDown').textContent = 'sin dato';
      $('polyUpBid').textContent = 'BID sin dato'; $('polyDownBid').textContent = 'BID sin dato';
      $('polyLiquidity').textContent = 'Sin datos del mercado';
      $('polyLink').href = 'https://polymarket.com';
      $('polyNote').textContent = 'Sin libro no hay precio ejecutable.';
      return;
    }
    $('polyTitle').textContent = p.title || p.slug;
    const px = v => v == null || v === '' ? null : Number(v);
    $('polyUp').textContent = centsTick(px(p.up?.ask));
    $('polyDown').textContent = centsTick(px(p.down?.ask));
    $('polyUpBid').textContent = 'BID ' + centsTick(px(p.up?.bid));
    $('polyDownBid').textContent = 'BID ' + centsTick(px(p.down?.bid));
    $('polyLiquidity').textContent = 'Liquidez informada: ' + (valid(Number(p.liquidity)) ? '$' + compact(Number(p.liquidity)) : 'sin dato');
    const marketUrl = safeHttpUrl(p.url);
    $('polyLink').href = marketUrl && marketUrl.startsWith('https://polymarket.com/') ? marketUrl : 'https://polymarket.com';
    const chain = /chain\.link/i.test((p.resolutionSource || '') + ' ' + (p.description || ''));
    const bookProblem = p.bookError || (p.up?.ask == null || p.down?.ask == null ? 'Libro incompleto: falta ask de UP o DOWN.' : '');
    $('polyNote').textContent = (bookProblem ? bookProblem + ' ' : '')
      + (chain ? 'Resolución Chainlink BTC/USD TWAP 60s. ' : 'Fuente de resolución la marca el mercado, no esta pantalla. ')
      + (p.bookSource === 'clob-ws' ? 'Libro CLOB por WebSocket. ' : 'Libro por REST de respaldo. ')
      + 'Comprar es cruzar el ask.';
  }

  function marketProbability(secondsLeft) {
    const twap = state.twap;
    const twapFresh = twap && state.twapAt && Date.now() - state.twapAt < 8000;
    if (twapFresh && twap.strikeReady && btcPrice(twap.strike) && valid(twap.sigma1m)) {
      const price = btcPrice(twap.livePrice) || btcPrice(twap.twapNow);
      const avgSoFar = secondsLeft < 60 && valid(twap.avgSoFar) ? twap.avgSoFar : price;
      return {
        pUp: valid(twap.pUp) ? twap.pUp : FiveTC.probUp({price, strike: twap.strike, sigma1m: twap.sigma1m, secsLeft: secondsLeft, avgSoFar}),
        strike: twap.strike,
        distance: valid(price) && valid(twap.strike) ? price - twap.strike : null,
        sigma1m: twap.sigma1m,
        source: twap.official ? 'gamma-oficial' : 'twap-estimado',
        official: !!twap.official
      };
    }
    const startSec = Math.floor(marketNowMs() / 300000) * 300;
    const rows = state.rows['1m'] || [];
    const startCandle = rows.find(r => Math.floor(r[0] / 300) * 300 === startSec);
    const strike = null;
    const closes = FiveTC.closedRows(rows, 60, marketNowMs() / 1000).map(r => r[4]);
    const diffs = [];
    for (let i = Math.max(1, closes.length - 60); i < closes.length; i++) diffs.push(closes[i] - closes[i - 1]);
    const avg = diffs.length ? diffs.reduce((a, b) => a + b, 0) / diffs.length : 0;
    const variance = diffs.length > 1 ? diffs.reduce((a, b) => a + (b - avg) ** 2, 0) / (diffs.length - 1) : NaN;
    const sigma1m = Math.sqrt(variance);
    const price = state.price;
    return {pUp: FiveTC.probUp({price, strike, sigma1m, secsLeft: secondsLeft, avgSoFar: price}),
      strike, distance: valid(price) && valid(strike) ? price - strike : null, sigma1m, source: 'apertura-1m', official: false};
  }
  function renderDecision() {
    const now = marketNowMs();
    const start = Math.floor(now / 300000) * 300000;
    const secondsLeft = Math.max(0, Math.ceil((start + 300000 - now) / 1000));
    const poly = state.polymarket;
    const quoteAgeMs = poly && poly.fetchedAt ? Date.now() - poly.fetchedAt : null;
    const model = marketProbability(secondsLeft);
    const priceAgeMs = state.twapAt ? Date.now() - state.twapAt : null;
    const learned = state.paper && state.paper.model;
    const board = state.paper && state.paper.board;
    const reading = FiveTC.windowReading(now, board);
    const locked = !!(reading.current && board && board.locked);
    const learnedReady = reading.action === 'UP' || reading.action === 'DOWN';
    const evaluation = FiveTC.tradeEvaluation({
      pUp: valid(model.pUp) ? model.pUp : (learnedReady && valid(learned.pLearned) ? learned.pLearned : model.pUp),
      askUp: poly?.up?.ask == null || poly?.up?.ask === '' ? null : Number(poly.up.ask), askDown: poly?.down?.ask == null || poly?.down?.ask === '' ? null : Number(poly.down.ask),
      calibrated: learnedReady, quoteAgeMs, distance: model.distance, sigma1m: model.sigma1m,
        officialStrike: !!model.official, officialPrice: !!(state.twap && btcPrice(state.twap.livePrice) && !state.twap.liveStale), geoblocked: !!(state.geoblock && state.geoblock.blocked), priceAgeMs
    });
    const action = reading.action;
    paintDecisionCard(reading);
    $('decisionAction').textContent = action;
    $('decisionAction').className = 'decision-action ' + (action === 'UP' ? 'up' : action === 'DOWN' ? 'down' : 'abstain');
    if ($('decisionConfidence')) {
      const showConfidence = (action === 'UP' || action === 'DOWN') && valid(reading.confidence);
      $('decisionConfidence').hidden = !showConfidence;
      $('decisionConfidence').textContent = showConfidence ? (reading.confidence * 100).toFixed(1) + '%' : '';
    }
    if ($('decisionEarly')) {
      const earlyTag = earlyLockTag(reading);
      $('decisionEarly').hidden = !earlyTag;
      $('decisionEarly').textContent = earlyTag;
    }
    if ($('decisionLock')) {
      $('decisionLock').textContent = action === 'WAIT'
        ? 'WAIT'
        : action === 'sin dato'
        ? 'sin dato'
        : locked
        ? 'Bloqueada · ' + (board.decisionAt || '') + ' · ask UP ' + centsTick(board.askUp) + ' · ask DOWN ' + centsTick(board.askDown) + ' · price to beat ' + (valid(board.priceToBeat) ? money(board.priceToBeat, 2) : 'sin dato') + ' · precio ' + (valid(board.livePrice) ? money(board.livePrice, 2) : 'sin dato') + '. No cambia.'
        : 'WAIT';
    }
    $('decisionEv').textContent = valid(model.pUp)
      ? 'P(UP) experimental: ' + (model.pUp * 100).toFixed(1) + '% · P(DOWN): ' + ((1 - model.pUp) * 100).toFixed(1) + '%. Barrera ' + (model.official ? 'oficial Gamma / Chainlink TWAP' : 'todavía no oficial') + '. Precio actual: TWAP Chainlink público de Polymarket.'
      : 'Probabilidad no disponible: se necesita precio, barrera y volatilidad.';
    const lines = evaluation.blockers.concat([
      'Candidata matemática: ' + evaluation.candidate,
      'Ventaja UP: ' + (valid(evaluation.edgeUp) ? (evaluation.edgeUp * 100).toFixed(2) + ' pp' : 'sin dato'),
      'Ventaja DOWN: ' + (valid(evaluation.edgeDown) ? (evaluation.edgeDown * 100).toFixed(2) + ' pp' : 'sin dato'),
      'Coste DOWN: ' + (valid(evaluation.costDown) ? centsTick(evaluation.costDown) : 'sin dato')
    ]);
    $('decisionReasons').innerHTML = lines
      .filter(r => !/restringe operar|solo lectura|no envía órdenes|no es una recomendación|no se recomienda apostar|operación real deshabilitada|no es una compra|no justifica|no dice que ese precio/i.test(r))
      .map(r => String(r).replace('NO APOSTAR', 'sin lado'))
      .slice(0, 7).map(r => `<li>${escapeHTML(r)}</li>`).join('');
    const micro = FiveTC.marketMicro(poly);
    const up = micro.up, down = micro.down;
    $('polyMid').textContent = centsTick(up.mid);
    $('polySpread').textContent = valid(up.spread) ? (up.spread * 100).toFixed(1) + '¢' : 'sin dato';
    $('polyAskSize').textContent = (valid(up.askSize) ? compact(up.askSize) : 'sin dato') + ' / DOWN ' + (valid(down.askSize) ? compact(down.askSize) : 'sin dato');
    $('polyFee').textContent = 'Comisión: $0.01 por cada $1. A 50¢ el coste de referencia es 51¢.';
    $('polyCost').textContent = valid(evaluation.costUp) ? centsTick(evaluation.costUp) + ' UP · ' + (valid(evaluation.costDown) ? centsTick(evaluation.costDown) : 'sin dato') + ' DOWN' : 'sin dato';
    $('strikeLabel').textContent = model.official ? 'BARRERA OFICIAL' : 'BARRERA ESTIMADA';
    $('heroStrikeLabel').textContent = model.official ? 'PRICE TO BEAT · OFICIAL' : 'PRICE TO BEAT · ESTIMADA';
    $('heroStrikeSource').textContent = model.official ? 'Gamma · TWAP Chainlink de resolución' : 'Estimada con Binance · no es la barrera oficial';
    const windowStart = Math.floor(marketNowMs() / 300000) * 300;
    const freshBeat = btcPrice(model.strike);
    if (freshBeat && model.official) {
      state.lastBeat = freshBeat;
      state.lastBeatWindow = windowStart;
    }
    const shownBeat = freshBeat || (state.lastBeatWindow === windowStart ? btcPrice(state.lastBeat) : null);
    $('heroStrikeValue').textContent = shownBeat ? btcText(shownBeat, 2) : 'sin dato';
    paintWindowChange(btcPrice(state.twap && state.twap.livePrice) || btcPrice(state.lastLive), windowStart);
    const check = state.twap && state.twap.priceCheck;
    if ($('liveMatchDot')) $('liveMatchDot').className = 'match-dot' + (check && check.liveMatch && !(state.twap && state.twap.liveStale) ? ' ok' : '');
    if ($('beatMatchDot')) $('beatMatchDot').className = 'match-dot' + (check && check.priceToBeatMatch ? ' ok' : '');
    $('distanceLabel').textContent = 'TWAP POLY − BARRERA';
    $('strikeValue').textContent = shownBeat ? btcText(shownBeat, 2) : 'sin dato';
    $('strikeDistance').textContent = valid(model.distance) ? (model.distance >= 0 ? '+' : '') + money(model.distance, 2) : 'sin dato';
    $('probabilityValue').textContent = valid(model.pUp) ? (model.pUp * 100).toFixed(1) + '%' : 'sin dato';
    renderPaper();
  }

  function renderPaper() {
    const box = $('paperSummary');
    if (!box) return;
    const p = state.paper;
    if (!p) { box.textContent = 'Registro en papel: esperando al servidor.'; return; }
    const badge = $('windowCountBadge');
    if (badge) {
      const n = Number(p.windowsTotal);
      badge.textContent = Number.isFinite(n) ? n.toLocaleString('en-US') + ' ventanas' : 'sin dato';
      badge.title = 'Base 8,589 + ventanas cerradas guardadas después';
    }
    const hit = p.directionN ? (p.directionHits / p.directionN * 100).toFixed(1) + '%' : 'sin dato';
    const brier = valid(p.brier) ? p.brier.toFixed(3) : 'sin dato';
    const pnl = valid(p.paperPnlPerShare) ? p.paperPnlPerShare.toFixed(3) : 'sin dato';
    const cron = p.lastCronAt ? ' · registro automático ' + p.lastCronAt : '';
    const paperNote = String(p.note || '').replace(/\s*No autoriza dinero real\.?/g, '').trim();
    box.textContent = 'Papel · resueltas ' + (p.resolved || 0) + ' / ' + (p.targetWindows || 2000) + ' · acierto ' + hit + ' · Brier ' + brier + ' · P&L/acción tras ask y comisión ' + pnl + cron + (paperNote ? ' · ' + paperNote : '');
    const buckets = $('paperBuckets');
    if (buckets) {
      const filled = (p.calibration || []).filter(b => b.n);
      buckets.textContent = filled.length
        ? 'Calibración: ' + filled.map(b => b.bucket + ' n=' + b.n + ' pred ' + (b.meanPredicted * 100).toFixed(0) + '% obs ' + (b.observedUp * 100).toFixed(0) + '%').join(' · ')
        : 'Calibración: todavía no hay ventanas resueltas en los tramos.';
    }
    const model = p.model || {};
    if ($('modelWindows')) $('modelWindows').textContent = (model.windowsLearned || 0) + ' / ' + (model.targetWindows || 3000);
    if ($('modelHit')) {
      $('modelHit').textContent = valid(model.recommendedHitRate)
        ? (model.recommendedHitRate * 100).toFixed(1) + '% · n=' + (model.recommendedN || 0)
        : 'sin dato · n=0';
    }
    if ($('modelCover')) $('modelCover').textContent = valid(model.coverage) ? (model.coverage * 100).toFixed(1) + '%' : 'sin dato';
    if ($('modelPnl')) {
      const mine = valid(model.pnlAfterFees) ? model.pnlAfterFees.toFixed(3) : 'sin dato';
      const theirs = valid(model.marketPnlAfterFees) ? model.marketPnlAfterFees.toFixed(3) : 'sin dato';
      $('modelPnl').textContent = mine + ' / ' + theirs;
    }
    if ($('modelInterval')) {
      const hitCi = valid(model.recommendedHitLow) && valid(model.recommendedHitHigh)
        ? 'acierto IC95 ' + (model.recommendedHitLow * 100).toFixed(1) + '–' + (model.recommendedHitHigh * 100).toFixed(1) + '%'
        : 'acierto IC95 sin dato';
      const pnlCi = valid(model.pnlLow) && valid(model.pnlHigh)
        ? 'P&L medio IC95 ' + model.pnlLow.toFixed(3) + '–' + model.pnlHigh.toFixed(3)
        : 'P&L medio IC95 sin dato';
      const edge = valid(model.edgeMin) ? 'margen exigido ' + (model.edgeMin * 100).toFixed(1) + ' pp' : '';
      $('modelInterval').textContent = hitCi + ' · ' + pnlCi + (edge ? ' · ' + edge : '') + ' · n recomendadas ' + (model.recommendedN || 0);
    }
    if ($('modelCalibration')) {
      const filledModel = (model.calibration || []).filter(b => b.n);
      const gate = model.gateOpen ? 'Umbral interno cumplido; la decisión pública sigue siendo la lectura del modelo.' : ((model.gateReasons && model.gateReasons[0]) || 'La puerta interna sigue midiendo la muestra.');
      $('modelCalibration').textContent = (filledModel.length
        ? 'Calibración: ' + filledModel.map(b => b.bucket + ' n=' + b.n + ' pred ' + (b.meanPredicted * 100).toFixed(0) + '% obs ' + (b.observedUp * 100).toFixed(0) + '%').join(' · ')
        : 'Calibración del modelo: todavía no hay ventanas aprendidas.') + ' · ' + gate;
    }
    if ($('modelUpdated')) $('modelUpdated').textContent = 'Última actualización: ' + (model.updatedAt || 'sin dato') + (valid(model.brier) ? ' · Brier modelo ' + model.brier.toFixed(3) : '') + (valid(model.marketBrier) ? ' · Brier mercado ' + model.marketBrier.toFixed(3) : '') + (model.modelHash ? ' · modelo ' + String(model.modelHash).slice(0, 12) : '');
    const board = p.board || {};
    if ($('learnCycle')) {
      $('learnCycle').textContent = board.learnLine || 'Último ciclo: todavía no hay un ciclo de aprendizaje.';
    }
    if ($('lessonSummary')) {
      const lessons = board.lessons || [];
      const timing = board.timing && board.timing.reason ? String(board.timing.reason).replace('Se espera a 90 s, o a 180 s si faltan datos.', 'No se decide antes de 180 s.') : '';
      $('lessonSummary').textContent = (lessons.length
        ? 'Lecciones: ' + lessons.map(item => item.condition + ' · fallo ' + (item.failRate * 100).toFixed(0) + '% · n=' + item.n).join(' · ')
        : 'Lecciones: todavía no hay suficientes ventanas repetidas.') + (timing ? ' · ' + timing : '');
    }
    if ($('historyList')) {
      const rows = board.history || [];
      $('historyList').innerHTML = rows.length ? rows.map(item => {
        const when = item.decisionAt || '';
        const side = item.decision === 'UP' || item.decision === 'DOWN' ? item.decision : 'ABSTENERSE';
        const confValue = Number(item.confidence);
        const conf = (side === 'UP' || side === 'DOWN') && Number.isFinite(confValue) ? ' · confianza ' + (confValue * 100).toFixed(1) + '%' : '';
        const elapsed = Number(item.elapsed);
        const early = item.earlyLock === true || (Number.isFinite(elapsed) && elapsed < 180 && (side === 'UP' || side === 'DOWN'));
        const earlyText = early && Number.isFinite(elapsed) ? ' · anticipada · ' + lockClock(elapsed) : '';
        return '<div class="history-item"><b>' + escapeHTML(side) + '</b> · ' + escapeHTML(item.outcome || 'sin dato')
          + conf + earlyText + ' · ' + escapeHTML(when)
          + '<br>Price to beat ' + btcText(item.priceToBeat, 2)
          + ' · precio al decidir ' + btcText(item.livePrice, 2)
          + ' · final ' + btcText(item.finalPrice, 2)
          + '<br>' + escapeHTML(item.why || '') + '</div>';
      }).join('') : '<div class="paper-line">Historial: esperando ventanas resueltas.</div>';
    }
    window.dispatchEvent(new Event('resize'));
  }

  function updateWindowClock() {
    const now = marketNowMs(), start = Math.floor(now / 300000) * 300000, end = start + 300000;
    const remaining = Math.max(0, Math.ceil((end - now) / 1000)), elapsed = now - start;
    const secondKey = start + ':' + remaining;
    if (secondKey === state.clockSecond && start === state.marketStart) return;
    state.clockSecond = secondKey;
    $('windowCountdown').textContent = String(Math.floor(remaining / 60)).padStart(2, '0') + ':' + String(remaining % 60).padStart(2, '0');
    $('windowProgress').style.width = (elapsed / 300000 * 100).toFixed(2) + '%';
    const zone = {timeZone: 'America/Costa_Rica', hour12: false};
    $('windowStart').textContent = 'INICIO ' + new Date(start).toLocaleTimeString('es-CR', zone) + ' · FIN ' + new Date(end).toLocaleTimeString('es-CR', zone);
    $('windowStatus').textContent = remaining < 10 ? 'CIERRE INMINENTE' : 'TIEMPO RESTANTE';
    $('clockSource').textContent = state.clockSynced ? 'RELOJ BINANCE → VENTANA UTC' : 'RELOJ LOCAL · SIN SYNC BINANCE';
    if (start !== state.marketStart) {
      state.marketStart = start;
      const mascot = $('mascot'); mascot.classList.remove('market-change'); void mascot.offsetWidth; mascot.classList.add('market-change');
      $('windowStatus').textContent = 'NUEVA VENTANA';
      paintDecisionCard({action: 'WAIT', confidence: null});
      if ($('decisionAction')) {
        $('decisionAction').textContent = 'WAIT';
        $('decisionAction').className = 'decision-action abstain';
      }
      if ($('decisionConfidence')) { $('decisionConfidence').hidden = true; $('decisionConfidence').textContent = ''; }
      if ($('decisionLock')) $('decisionLock').textContent = 'WAIT';
      pruneTrades();
      renderRangeAndFlow();
      loadPolymarket(start, true);
      renderDecision();
    }
    $('localClock').textContent = new Date(now).toLocaleTimeString('es-CR', zone);
    if (state.polymarket) renderDecision();
    const board = state.paper && state.paper.board;
    const locked = !!(board && board.locked && Number(board.windowStart) === Math.floor(start / 1000));
    const elapsedSec = elapsed / 1000;
    if (!locked && elapsedSec >= 60 && elapsedSec < 300) {
      const crossed = FiveTC.minuteThreeDue(now, Math.floor(start / 1000));
      if (crossed || !state.paperClockAt || Date.now() - state.paperClockAt >= 1000) {
        state.paperClockAt = Date.now();
        requestPaper();
      }
    }
  }

  function requestPaper() {
    if (state.paperBusy) return;
    state.paperBusy = true;
    loadPaper().catch(() => {}).finally(() => { state.paperBusy = false; });
  }

  async function refreshCore(initial = false) {
    if (state.refreshBusy) return; state.refreshBusy = true;
    try {
      const jobs = initial || !state.rows['1m']?.length
        ? [['1m', 1000], ['5m', 300], ['15m', 160], ['1h', 120]]
        : [['1m', 5], ['5m', 3], ['15m', 3], ['1h', 3]];
      const tasks = jobs.map(([iv, n]) => loadKlines(iv, n).then(
        () => ({status: 'fulfilled', iv}),
        reason => ({status: 'rejected', iv, reason})
      ));
      await Promise.all(tasks.filter((_, index) => jobs[index][0] === '1m' || jobs[index][0] === '5m'));
      if (state.rows['1m']?.length && state.rows['5m']?.length) {
        if (!(state.wsState === 'live' && Date.now() - state.wsAt < 4000)) await loadTicker().catch(() => {});
        renderAll();
      }
      const results = await Promise.all(tasks);
      if (!state.rows['1m']?.length || !state.rows['5m']?.length) throw new Error('No se pudo recuperar el histórico principal de Binance');
      if (!(state.wsState === 'live' && Date.now() - state.wsAt < 4000)) await loadTicker().catch(() => {});
      state.lastSnapshotAt = Date.now();
      const failures = results.filter(r => r.status === 'rejected');
      if (failures.length) console.warn('5TC: temporalidades incompletas', failures.map(x => x.reason && x.reason.message));
      renderAll();
      if (initial) loadSessionMinutes().then(() => { renderIndicators(); renderRangeAndFlow(); }).catch(() => {});
    } catch (e) {
      console.warn('5TC refresh:', e.message);
      renderConnection();
      if (!state.rows['1m']?.length) {
        const blocked = {direction: 'WAIT', score: null, blocked: true, features: [], reason: 'Binance no está entregando datos. La señal queda bloqueada.', status: 'Sin histórico'};
        state.lastSignal = blocked;
        paintSignal(blocked);
        renderDecision();
      }
    } finally { state.refreshBusy = false; }
  }
  function renderAll() {
    renderTicker(); renderTimeframes(); renderIndicators(); renderRangeAndFlow(); computeSignal(); renderConnection();
  }
  function backgroundActive() {
    return !document.hidden || state.backgroundOn;
  }
  function paintBackgroundToggle() {
    const button = $('bgToggle');
    if (!button) return;
    button.classList.toggle('on', state.backgroundOn);
    button.setAttribute('aria-pressed', state.backgroundOn ? 'true' : 'false');
    button.textContent = state.backgroundOn ? 'BG ON' : 'BG OFF';
    if (state.backgroundPlatform === 'web') {
      button.title = 'En la web solo funciona mientras la pestaña esté abierta.';
    } else if (state.backgroundPlatform === 'android') {
      button.title = state.backgroundOn
        ? 'Segundo plano encendido. Sigue recogiendo ventanas con la app cerrada o minimizada.'
        : 'Segundo plano apagado. Al cerrar la app no queda nada corriendo.';
    } else {
      button.title = state.backgroundOn
        ? 'Segundo plano encendido. La app sigue en la bandeja y recoge ventanas.'
        : 'Segundo plano apagado. Al cerrar la ventana no queda nada corriendo.';
    }
  }
  async function loadBackground() {
    const saved = recall('background');
    if (saved === true || saved === false) state.backgroundOn = saved;
    try {
      const info = await fetchWithTimeout(API + '/background', 4000);
      state.backgroundPlatform = info.platform || 'web';
      if (info.platform && info.platform !== 'web' && typeof info.enabled === 'boolean') state.backgroundOn = info.enabled;
    } catch (_) {
      state.backgroundPlatform = 'web';
    }
    paintBackgroundToggle();
  }
  async function setBackground(on) {
    state.backgroundOn = !!on;
    remember('background', state.backgroundOn);
    paintBackgroundToggle();
    if (state.backgroundPlatform !== 'web') {
      try {
        await fetch(API + '/background', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enabled: state.backgroundOn})});
      } catch (_) {}
    }
  }
  function startPolling() {
    clearInterval(state.restTimer);
    state.restTimer = setInterval(() => { if (backgroundActive()) refreshCore(false); }, 60000);
    setInterval(() => {
      if (!backgroundActive()) return;
      const live = state.wsState === 'live' && state.wsAt && Date.now() - state.wsAt < 4000;
      if (!live) loadTicker().catch(() => renderConnection());
    }, 3000);
    setInterval(() => { if (backgroundActive()) loadTicker().catch(() => {}); }, 30000);
    setInterval(() => { if (backgroundActive()) loadDepth().catch(() => {}); }, 18000);
    setInterval(() => { if (backgroundActive()) loadFutures().catch(() => {}); }, 60000);
    setInterval(() => { if (backgroundActive()) loadFear().catch(() => {}); }, 300000);
    setInterval(() => { if (backgroundActive() && state.lastSnapshotAt && Date.now() - state.lastSnapshotAt > 70000) refreshCore(false); }, 15000);
    setInterval(() => { if (backgroundActive() && (!state.rows['1m']?.length || !state.rows['5m']?.length)) refreshCore(true); }, 5000);
    setInterval(() => {
      if (!backgroundActive() || !state.marketStart) return;
      const clobLive = state.clobState === 'live' && state.clobAt && Date.now() - state.clobAt < 8000;
      if (!clobLive) loadPolymarket(state.marketStart, true);
    }, 2000);
    setInterval(() => {
      if (backgroundActive() && state.marketStart && state.clobState === 'live') loadPolymarket(state.marketStart, true);
    }, 20000);
    const pollTwap = () => {
      const next = () => {
        const ready = btcPrice(state.twap && state.twap.livePrice) && !(state.twap && state.twap.liveStale) && state.twap && state.twap.official && btcPrice(state.twap.strike);
        state.twapRetry = setTimeout(pollTwap, ready ? 1000 : 400);
      };
      if (!backgroundActive()) { next(); return; }
      loadTwap().catch(() => {}).finally(next);
    };
    pollTwap();
    setInterval(() => { if (backgroundActive()) requestPaper(); }, 5000);
    setInterval(() => { if (backgroundActive()) loadMacro().catch(() => {}); }, 300000);
    setInterval(() => { if (backgroundActive() && state.clobState !== 'live' && state.polymarket?.found) connectClob(); }, 15000);
    setInterval(() => { if (backgroundActive()) syncServerClock(); }, 300000);
    setInterval(() => { if (backgroundActive()) { renderIndicators(); renderTimeframes(); computeSignal(); renderConnection(); } }, 5000);
  }

  function startClock() {
    if (state.clockStarted) return;
    state.clockStarted = true;
    updateWindowClock();
    const tick = () => updateWindowClock();
    try {
      const blob = new Blob(['setInterval(function(){ postMessage(1); }, 250);'], {type: 'text/javascript'});
      state.clockWorker = new Worker(URL.createObjectURL(blob));
      state.clockWorker.onmessage = tick;
    } catch (_) {}
    setInterval(tick, 250);
    document.addEventListener('visibilitychange', tick);
    window.addEventListener('pageshow', tick);
    window.addEventListener('focus', tick);
  }

  async function loadTwap() {
    const data = await fetchWithTimeout(API + '/twap', 8000);
    const windowStart = Math.floor(marketNowMs() / 300000) * 300;
    if (data && data.windowStart != null && Number(data.windowStart) !== windowStart) {
      if (state.twap && Number(state.twap.windowStart) === windowStart) return;
      data.liveStale = true;
      data.official = false;
      data.strike = null;
      data.priceToBeat = null;
      data.strikeReady = false;
    }
    const previous = state.twap && Number(state.twap.windowStart) === windowStart ? state.twap : null;
    if (previous) {
      if (!btcPrice(data.livePrice) && btcPrice(previous.livePrice)) {
        data.livePrice = previous.livePrice;
        data.twapNow = previous.twapNow || previous.livePrice;
        data.liveStale = true;
      }
      if (!btcPrice(data.strike) && btcPrice(previous.strike) && previous.official) {
        data.strike = previous.strike;
        data.priceToBeat = previous.priceToBeat || previous.strike;
        data.official = true;
        data.strikeReady = true;
      }
    }
    if (!btcPrice(data.livePrice)) data.livePrice = null;
    if (!btcPrice(data.strike)) data.strike = null;
    state.twap = data;
    state.twapAt = Date.now();
    if (btcPrice(data.livePrice) || btcPrice(data.strike)) remember('twap', data);
    renderDecision();
    renderTicker();
  }
  async function loadPaper() {
    state.paper = await fetchWithTimeout(API + '/paper', 8000);
    remember('paper', state.paper);
    renderPaper();
    renderDecision();
  }
  async function loadGeoblock() {
    try {
      const local = await fetchWithTimeout('https://polymarket.com/api/geoblock', 6000);
      state.geoblock = {blocked: !!local.blocked, country: local.country, region: local.region, note: 'Comprobado desde tu navegador.'};
    } catch (_) {
      try { state.geoblock = await fetchWithTimeout(API + '/geoblock', 8000); }
      catch (_) { state.geoblock = null; }
    }
    renderDecision();
  }

  function openModal(id) { $(id).hidden = false; document.body.style.overflow = 'hidden'; }
  function closeModal(id) { $(id).hidden = true; document.body.style.overflow = ''; }
  function setupModals() {
    $('feedbackOpen').addEventListener('click', () => openModal('feedbackModal'));
    $('feedbackFooter').addEventListener('click', () => openModal('feedbackModal'));
    $('adminOpen').addEventListener('click', () => {
      openModal('adminModal');
      if (state.authMode === 'identity') {
        $('adminLoginForm').hidden = true;
        loadAdminStats();
      }
    });
    document.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', () => closeModal(b.dataset.close)));
    document.querySelectorAll('.modal-backdrop').forEach(m => m.addEventListener('click', e => { if (e.target === m) closeModal(m.id); }));
    document.addEventListener('keydown', e => { if (e.key === 'Escape') document.querySelectorAll('.modal-backdrop:not([hidden])').forEach(m => closeModal(m.id)); });
    $('feedbackForm').addEventListener('submit', submitFeedback);
    $('adminLoginForm').addEventListener('submit', adminLogin);
    $('newsRefresh').addEventListener('click', () => loadNews(true));
    $('refreshBtn').addEventListener('click', () => { refreshCore(true); loadPolymarket(state.marketStart, true); loadNews(true); });
  }
  async function submitFeedback(e) {
    e.preventDefault();
    const form = e.currentTarget, btn = form.querySelector('button[type=submit]'), status = $('feedbackStatus');
    const fd = new FormData(form);
    const payload = {name: String(fd.get('name') || '').trim(), email: String(fd.get('email') || '').trim(), message: String(fd.get('message') || '').trim(), website: String(fd.get('website') || '')};
    if (payload.message.length < 12) { status.textContent = 'Escribe un comentario un poco más largo.'; return; }
    btn.disabled = true; status.textContent = 'Enviando…';
    try {
      const r = await fetch(API + '/comments', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)}), d = await r.json();
      if (!r.ok) throw new Error(d.error || 'No se pudo guardar el comentario');
      status.textContent = d.email_sent ? 'Comentario guardado y correo enviado.' : 'Comentario guardado. El correo del servidor aún no está configurado.';
      form.reset(); setTimeout(() => closeModal('feedbackModal'), 2200);
    } catch (err) { status.textContent = err.message || 'Error de conexión. Inténtalo de nuevo.'; }
    finally { btn.disabled = false; }
  }
  async function adminLogin(e) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget), password = String(fd.get('password') || '');
    $('adminStatus').textContent = 'Verificando…';
    try {
      const r = await fetch(API + '/admin/login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({password})}), d = await r.json();
      if (!r.ok) throw new Error(d.error || 'Acceso no autorizado');
      $('adminStatus').textContent = 'Sesión privada activa.';
      await loadAdminStats();
    } catch (err) { $('adminStatus').textContent = err.message; }
  }
  async function loadAdminStats() {
    try {
      const r = await fetch(API + '/admin/stats', {cache: 'no-store'}), d = await r.json();
      if (!r.ok) throw new Error(d.error || 'No autorizado');
      $('adminStats').hidden = false;
      $('adminStats').innerHTML = `<div class="admin-stat"><span>VISITAS TOTALES</span><b>${Number(d.total_views || 0).toLocaleString('en-US')}</b></div><div class="admin-stat"><span>ÚNICOS ESTIMADOS</span><b>${Number(d.unique_total || 0).toLocaleString('en-US')}</b></div><div class="admin-stat"><span>ÚNICOS HOY</span><b>${Number(d.unique_today || 0).toLocaleString('en-US')}</b></div><div class="admin-stat"><span>VISTAS HOY</span><b>${Number(d.today_views || 0).toLocaleString('en-US')}</b></div><div class="admin-stat"><span>COMENTARIOS</span><b>${Number(d.total_comments || 0).toLocaleString('en-US')}</b></div><div class="admin-comments">${(d.comments || []).length ? d.comments.map(c => `<div class="admin-comment"><small>${escapeHTML(c.created_at)} · ${escapeHTML(c.name || 'Anónimo')} · ${c.email_sent ? 'CORREO ENVIADO' : 'PENDIENTE DE CORREO'}</small>${escapeHTML(c.message)}</div>`).join('') : '<div class="admin-comment">Todavía no hay comentarios.</div>'}</div>`;
    } catch (err) { $('adminStats').hidden = true; $('adminStatus').textContent = err.message; }
  }
  async function registerVisit() {
    try { await fetch(API + '/visit', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path: '/'})}); } catch (_) {}
  }
  function scheduleSecondary() {
    const run = () => {
      loadNews(true);
      loadMacro().catch(() => {});
      loadFutures().catch(() => {});
      loadFear().catch(() => {});
    };
    if (window.requestIdleCallback) requestIdleCallback(run, {timeout: 1800});
    else setTimeout(run, 900);
  }

  function paintCache() {
    const twap = recall('twap');
    if (twap && (btcPrice(twap.livePrice) || btcPrice(twap.strike))) {
      if (!btcPrice(twap.livePrice)) twap.livePrice = null;
      twap.liveStale = true;
      state.twap = twap;
      state.twapAt = 0;
      if (btcPrice(twap.livePrice)) state.lastLive = btcPrice(twap.livePrice);
      renderTicker();
      renderDecision();
    }
    const paper = recall('paper');
    if (paper) { state.paper = paper; renderPaper(); }
    const futures = recall('futures');
    if (futures && futures.premium) {
      const premium = futures.premium, oi = futures.openInterest || {};
      state.futures = {funding: Number(premium.lastFundingRate), mark: Number(premium.markPrice), index: Number(premium.indexPrice), oi: Number(oi.openInterest), prevOi: null, at: Date.now(), stale: true};
      renderFundamentals();
    }
    const fear = recall('fear');
    if (fear) { state.fear = fear; renderFundamentals(); }
  }
  function boot() {
    setupModals();
    paintCache();
    startClock();
    registerVisit();
    connectSocket();
    startPolling();
    loadTicker().catch(() => renderConnection());
    loadTwap().catch(() => {});
    if (!state.polymarket) loadPolymarket(state.marketStart || marketNowMs(), true);
    refreshCore(true);
    syncServerClock().then(() => updateWindowClock()).catch(() => {});
    loadDepth().catch(() => {});
    fetch(API + '/health').then(r => r.json()).then(d => { state.authMode = d.auth || 'password'; }).catch(() => {});
    loadPaper().catch(() => {});
    loadBackground().catch(() => paintBackgroundToggle());
    if ($('bgToggle')) $('bgToggle').addEventListener('click', () => setBackground(!state.backgroundOn));
    loadGeoblock().catch(() => {});
    scheduleSecondary();
    window.addEventListener('resize', () => { renderIndicators(); });
    document.addEventListener('visibilitychange', () => { if (!document.hidden) { refreshCore(false); loadTicker().catch(() => {}); loadTwap().catch(() => {}); } });
  }
  boot();
})();
