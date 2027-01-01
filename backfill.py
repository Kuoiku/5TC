#!/usr/bin/env python3
"""Rebuild past BTC 5-minute windows and pretrain the live residual model.

Raw downloads stay in data/backfill-cache/ and are not part of the repo.
The shipped result is model/pretrained.json plus the metrics printed at the end.
"""
from __future__ import annotations

import bisect
import gzip
import hashlib
import json
import math
import random
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import decide
import learn
import server

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "data" / "backfill-cache"
MODEL_PATH = ROOT / "model" / "pretrained.json"
METRICS_PATH = CACHE / "metrics.json"
LOCKS = (0, 60, 90, 120, 180)
SERIES_ID = "10684"
UA = "5TC-BTC-Decision-Desk/1.11 (+historical reconstruction)"
TRAIN_SHARE = 0.70
VALID_SHARE = 0.15
FILL_AFTER_S = 15
BOOTSTRAP_N = 800
BOOTSTRAP_SEED = 11
BOOTSTRAP_BLOCK_DAYS = 7
WORKERS = 40

_rate_lock = threading.Lock()
_next_slot = 0.0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def cache_db() -> sqlite3.Connection:
    CACHE.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CACHE / "index.sqlite3", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(
        """CREATE TABLE IF NOT EXISTS events (
            window_start INTEGER PRIMARY KEY,
            slug TEXT,
            condition_id TEXT,
            token_up TEXT,
            price_to_beat REAL,
            final_price REAL,
            outcome TEXT,
            closed INTEGER
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS trades (
            window_start INTEGER PRIMARY KEY,
            payload TEXT NOT NULL,
            n INTEGER NOT NULL,
            fetched_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS twap (
            window_start INTEGER PRIMARY KEY,
            payload TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS binance_day (
            day TEXT PRIMARY KEY,
            payload BLOB NOT NULL,
            n INTEGER NOT NULL
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )"""
    )
    return con


def pace(min_interval: float = 0.004) -> None:
    global _next_slot
    with _rate_lock:
        now = time.time()
        wait = _next_slot - now
        _next_slot = max(now, _next_slot) + min_interval
    if wait > 0:
        time.sleep(wait)


def _http_json_once(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"})
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                if raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                box["value"] = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=worker, name="backfill-http", daemon=True)
    thread.start()
    thread.join(timeout + 1.0)
    if thread.is_alive():
        raise TimeoutError("la petición histórica no terminó a tiempo")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def http_json(url: str, timeout: float = 8, retries: int = 4) -> Any:
    last: Exception | None = None
    for attempt in range(retries):
        pace()
        try:
            return _http_json_once(url, timeout)
        except Exception as exc:
            last = exc
            time.sleep(min(4.0, 0.3 * (2 ** attempt)))
    raise last or RuntimeError("sin respuesta")


def window_start_of(slug: str) -> int | None:
    prefix = "btc-updown-5m-"
    if not slug.startswith(prefix):
        return None
    try:
        start = int(slug[len(prefix):])
    except ValueError:
        return None
    return start if start % 300 == 0 else None


def outcome_of(beat: float | None, final: float | None, prices: Any, outcomes: Any) -> str | None:
    if beat is not None and final is not None:
        return "UP" if final >= beat else "DOWN"
    try:
        nums = [float(x) for x in (prices or [])]
        names = [str(x).upper() for x in (outcomes or [])]
    except (TypeError, ValueError):
        return None
    if len(nums) < 2 or len(names) < 2 or max(nums) < 0.95:
        return None
    winner = names[nums.index(max(nums))]
    return winner if winner in ("UP", "DOWN") else None


def download_events() -> int:
    con = cache_db()
    cursor = con.execute("SELECT value FROM meta WHERE key='events_cursor'").fetchone()
    cursor = None if not cursor else cursor[0]
    done = con.execute("SELECT value FROM meta WHERE key='events_done'").fetchone()
    pages = 0
    stored = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    print(f"gamma: ya hay {stored} eventos", flush=True)
    if done and done[0] == "1" and stored > 1000:
        con.close()
        print(f"gamma: listo, {stored} eventos", flush=True)
        return stored
    while True:
        params = {"series_id": SERIES_ID, "limit": "100", "closed": "true"}
        if cursor:
            params["after_cursor"] = cursor
        url = "https://gamma-api.polymarket.com/events/keyset?" + urllib.parse.urlencode(params)
        payload = http_json(url, timeout=20)
        events = payload.get("events") if isinstance(payload, dict) else None
        if not isinstance(events, list) or not events:
            break
        rows = []
        for event in events:
            if not isinstance(event, dict):
                continue
            start = window_start_of(str(event.get("slug") or ""))
            if start is None:
                continue
            markets = event.get("markets") or []
            market = markets[0] if markets and isinstance(markets[0], dict) else {}
            meta = event.get("eventMetadata") if isinstance(event.get("eventMetadata"), dict) else {}
            beat = learn._num(meta.get("priceToBeat"))
            final = learn._num(meta.get("finalPrice"))
            try:
                prices = json.loads(market.get("outcomePrices") or "[]")
                outcomes = json.loads(market.get("outcomes") or "[]")
                tokens = json.loads(market.get("clobTokenIds") or "[]")
            except json.JSONDecodeError:
                prices, outcomes, tokens = [], [], []
            token_up = None
            if len(tokens) >= 2 and len(outcomes) >= 2:
                names = [str(x) for x in outcomes]
                token_up = tokens[names.index("Up")] if "Up" in names else tokens[0]
            rows.append((
                start,
                event.get("slug"),
                market.get("conditionId"),
                token_up,
                beat,
                final,
                outcome_of(beat, final, prices, outcomes),
                1 if event.get("closed") else 0,
            ))
        con.executemany(
            """INSERT INTO events(window_start, slug, condition_id, token_up, price_to_beat, final_price, outcome, closed)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(window_start) DO UPDATE SET
                 slug=excluded.slug, condition_id=excluded.condition_id, token_up=excluded.token_up,
                 price_to_beat=COALESCE(excluded.price_to_beat, events.price_to_beat),
                 final_price=COALESCE(excluded.final_price, events.final_price),
                 outcome=COALESCE(excluded.outcome, events.outcome), closed=excluded.closed""",
            rows,
        )
        nxt = payload.get("next_cursor")
        if nxt and nxt == cursor:
            raise RuntimeError("Gamma repitió el cursor; se detiene para no duplicar")
        cursor = nxt
        con.execute("INSERT INTO meta(key, value) VALUES ('events_cursor', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (cursor or "",))
        con.commit()
        pages += 1
        if pages > 5000:
            raise RuntimeError("Gamma superó el tope de páginas")
        if pages % 20 == 0:
            n = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            print(f"gamma: páginas {pages}, eventos {n}", flush=True)
        if not cursor:
            break
    n = con.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    con.execute("INSERT INTO meta(key, value) VALUES ('events_done', '1') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    con.commit()
    con.close()
    print(f"gamma: listo, {n} eventos", flush=True)
    return n


def up_price(trade: dict[str, Any]) -> float | None:
    price = learn._num(trade.get("price"))
    if price is None:
        return None
    outcome = str(trade.get("outcome") or "")
    if outcome.lower() == "down" or trade.get("outcome_index") == 1:
        price = 1.0 - price
    if price < 0 or price > 1:
        return None
    return price


def fetch_trades(start: int, condition: str) -> list[list[float]]:
    cursor = None
    kept: list[list[float]] = []
    pages = 0
    while pages < 40:
        params = {"condition": condition, "limit": "1000"}
        if cursor:
            # Some pages advance only when the condition stays on the cursor request.
            params["cursor"] = cursor
        payload = http_json("https://data-api.polymarket.com/v2/trades?" + urllib.parse.urlencode(params), timeout=15)
        rows = payload.get("data") if isinstance(payload, dict) else None
        if (not isinstance(rows, list) or not rows) and cursor:
            payload = http_json(
                "https://data-api.polymarket.com/v2/trades?" + urllib.parse.urlencode({"cursor": cursor}),
                timeout=15,
            )
            rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            break
        pages += 1
        oldest = None
        for trade in rows:
            if not isinstance(trade, dict):
                continue
            try:
                stamp = int(trade.get("timestamp"))
            except (TypeError, ValueError):
                continue
            oldest = stamp if oldest is None else min(oldest, stamp)
            if stamp < start or stamp > start + 180:
                continue
            price = up_price(trade)
            if price is None:
                continue
            kept.append([stamp, price])
        pagination = payload.get("pagination") if isinstance(payload, dict) else {}
        if oldest is not None and oldest < start:
            break
        if not pagination.get("has_more"):
            break
        cursor = pagination.get("next_cursor")
        if not cursor:
            break
    kept.sort(key=lambda item: item[0])
    return kept


def download_trades() -> None:
    con = cache_db()
    pending = con.execute(
        """SELECT e.window_start, e.condition_id FROM events e
           LEFT JOIN trades t ON t.window_start=e.window_start
           WHERE t.window_start IS NULL AND e.condition_id IS NOT NULL
             AND e.outcome IN ('UP','DOWN') AND e.price_to_beat IS NOT NULL
           ORDER BY e.window_start"""
    ).fetchall()
    con.close()
    print(f"trades: faltan {len(pending)}", flush=True)
    done = 0

    def job(row: sqlite3.Row) -> tuple[int, list[list[float]] | None]:
        try:
            return int(row["window_start"]), fetch_trades(int(row["window_start"]), str(row["condition_id"]))
        except Exception as exc:
            print(f"trades: fallo {row['window_start']}: {exc}", flush=True)
            return int(row["window_start"]), None

    with ThreadPoolExecutor(WORKERS) as pool:
        futures = [pool.submit(job, row) for row in pending]
        batch = []
        for future in as_completed(futures):
            start, tape = future.result()
            if tape is None:
                continue
            batch.append((start, json.dumps(tape), len(tape), utc_now()))
            done += 1
            if len(batch) >= 40:
                con = cache_db()
                con.executemany(
                    "INSERT OR REPLACE INTO trades(window_start, payload, n, fetched_at) VALUES (?,?,?,?)",
                    batch,
                )
                con.commit()
                con.close()
                batch = []
            if done % 200 == 0:
                print(f"trades: {done}/{len(pending)}", flush=True)
        if batch:
            con = cache_db()
            con.executemany(
                "INSERT OR REPLACE INTO trades(window_start, payload, n, fetched_at) VALUES (?,?,?,?)",
                batch,
            )
            con.commit()
            con.close()
    print("trades: listo", flush=True)


def iso_z(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_twap(start: int) -> list[list[float]]:
    query = urllib.parse.urlencode({
        "symbol": "BTC",
        "eventStartTime": iso_z(start),
        "twapEnabled": "true",
        "historySeed": "false",
        "twapLookbackSeconds": "60",
        "variant": "fiveminute",
        "endDate": iso_z(start + 300),
    })
    payload = http_json("https://polymarket.com/api/crypto/price-history?" + query, timeout=12)
    points = []
    if isinstance(payload, list):
        for item in payload:
            if not isinstance(item, dict):
                continue
            stamp = learn._num(item.get("timestamp"))
            price = learn._num(item.get("value"))
            if stamp is None or price is None:
                continue
            points.append([int(stamp // 1000), price])
    points.sort(key=lambda item: item[0])
    return points


def download_twap() -> None:
    con = cache_db()
    newest = con.execute("SELECT MAX(window_start) FROM events").fetchone()[0] or int(time.time())
    floor = int(newest) - 32 * 86400
    pending = con.execute(
        """SELECT e.window_start FROM events e
           LEFT JOIN twap t ON t.window_start=e.window_start
           WHERE t.window_start IS NULL AND e.window_start >= ? AND e.outcome IN ('UP','DOWN')
           ORDER BY e.window_start""",
        (floor,),
    ).fetchall()
    con.close()
    print(f"twap: faltan {len(pending)}", flush=True)

    def job(row: sqlite3.Row) -> tuple[int, list[list[float]] | None]:
        try:
            return int(row["window_start"]), fetch_twap(int(row["window_start"]))
        except Exception as exc:
            print(f"twap: fallo {row['window_start']}: {exc}", flush=True)
            return int(row["window_start"]), None

    done = 0
    with ThreadPoolExecutor(12) as pool:
        futures = [pool.submit(job, row) for row in pending]
        batch = []
        for future in as_completed(futures):
            start, points = future.result()
            if points is None:
                continue
            batch.append((start, json.dumps(points), utc_now()))
            done += 1
            if len(batch) >= 30:
                con = cache_db()
                con.executemany("INSERT OR REPLACE INTO twap(window_start, payload, fetched_at) VALUES (?,?,?)", batch)
                con.commit()
                con.close()
                batch = []
            if done % 200 == 0:
                print(f"twap: {done}/{len(pending)}", flush=True)
        if batch:
            con = cache_db()
            con.executemany("INSERT OR REPLACE INTO twap(window_start, payload, fetched_at) VALUES (?,?,?)", batch)
            con.commit()
            con.close()
    print("twap: listo", flush=True)


def download_binance() -> None:
    con = cache_db()
    bounds = con.execute("SELECT MIN(window_start), MAX(window_start) FROM events WHERE price_to_beat IS NOT NULL").fetchone()
    con.close()
    if not bounds or bounds[0] is None:
        return
    start_day = int(bounds[0]) - (int(bounds[0]) % 86400)
    end_day = int(bounds[1]) - (int(bounds[1]) % 86400)
    days = list(range(start_day, end_day + 1, 86400))
    con = cache_db()
    have = {row[0] for row in con.execute("SELECT day FROM binance_day")}
    con.close()
    pending = [day for day in days if str(day) not in have]
    print(f"binance: faltan {len(pending)} días", flush=True)

    def job(day: int) -> tuple[str, bytes, int]:
        samples: list[list[float]] = []
        cursor = day * 1000
        end_ms = (day + 86400) * 1000
        while cursor < end_ms:
            url = (
                "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1s"
                f"&startTime={cursor}&endTime={end_ms - 1}&limit=1000"
            )
            payload = http_json(url, timeout=15)
            if not isinstance(payload, list) or not payload:
                break
            for row in payload:
                try:
                    samples.append([int(row[0]) // 1000, float(row[4])])
                except (TypeError, ValueError, IndexError):
                    continue
            last = int(payload[-1][0])
            nxt = last + 1000
            if nxt <= cursor:
                break
            cursor = nxt
            if len(payload) < 1000:
                break
        blob = gzip.compress(json.dumps(samples).encode("utf-8"))
        return str(day), blob, len(samples)

    done = 0
    with ThreadPoolExecutor(8) as pool:
        futures = [pool.submit(job, day) for day in pending]
        for future in as_completed(futures):
            day, blob, n = future.result()
            con = cache_db()
            con.execute("INSERT OR REPLACE INTO binance_day(day, payload, n) VALUES (?,?,?)", (day, blob, n))
            con.commit()
            con.close()
            done += 1
            if done % 10 == 0:
                print(f"binance: {done}/{len(pending)}", flush=True)
    print("binance: listo", flush=True)


def last_at(points: list[list[float]], stamp: int) -> float | None:
    chosen = None
    for ts, price in points:
        if ts <= stamp:
            chosen = price
        else:
            break
    return chosen


def path_until(points: list[list[float]], stamp: int) -> list[tuple[int, float]]:
    end = bisect.bisect_right(points, stamp, key=lambda item: item[0])
    return [(int(ts), float(price)) for ts, price in points[:end]]


def sigma_1m(samples: list[tuple[int, float]]) -> float | None:
    if len(samples) < 70:
        return None
    by_min: dict[int, float] = {}
    for stamp, price in samples:
        by_min[stamp // 60] = price
    closes = [by_min[key] for key in sorted(by_min)]
    if len(closes) < 8:
        return None
    diffs = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    mean = sum(diffs) / len(diffs)
    var = sum((diff - mean) ** 2 for diff in diffs) / (len(diffs) - 1)
    return var ** 0.5


def twap_avg(samples: list[tuple[int, float]], stamp: int, window: int = 60) -> float | None:
    vals = [price for ts, price in samples if stamp - window < ts <= stamp]
    if len(vals) < 8:
        return None
    return sum(vals) / len(vals)


_BINANCE_DAYS: dict[int, list[tuple[int, float]]] = {}


def binance_day(day: int) -> list[tuple[int, float]]:
    if day in _BINANCE_DAYS:
        return _BINANCE_DAYS[day]
    if len(_BINANCE_DAYS) > 8:
        _BINANCE_DAYS.clear()
    con = cache_db()
    row = con.execute("SELECT payload FROM binance_day WHERE day=?", (str(day),)).fetchone()
    con.close()
    if not row:
        _BINANCE_DAYS[day] = []
        return []
    samples = json.loads(gzip.decompress(row["payload"]).decode("utf-8"))
    _BINANCE_DAYS[day] = [(int(ts), float(price)) for ts, price in samples]
    return _BINANCE_DAYS[day]


def binance_slice(start: int, end: int, lookback: int = 180) -> list[tuple[int, float]]:
    day = start - (start % 86400)
    samples = binance_day(day - 86400) + binance_day(day) + binance_day(day + 86400)
    left = bisect.bisect_left(samples, start - lookback, key=lambda item: item[0])
    right = bisect.bisect_right(samples, end, key=lambda item: item[0])
    return samples[left:right]


def last_point(points: list[list[float]], stamp: int) -> tuple[int, float] | None:
    index = bisect.bisect_right(points, stamp, key=lambda item: item[0]) - 1
    if index < 0:
        return None
    ts, price = points[index]
    return int(ts), float(price)


def first_after(points: list[list[float]], stamp: int, horizon: int) -> tuple[int, float] | None:
    index = bisect.bisect_right(points, stamp, key=lambda item: item[0])
    if index >= len(points):
        return None
    ts, price = points[index]
    if stamp < ts <= stamp + horizon:
        return int(ts), float(price)
    return None


def historical_features(p_up: float, market: float, spot: float, strike: float, lock: int) -> list[float]:
    """Same four live features, but the market input is a real pre-lock trade, never a 0.5 fill."""
    distance = learn._clip(((spot - strike) / strike) * 100, -5, 5)
    physics = learn._clip(p_up, 0.02, 0.98)
    anchor = learn._clip(market, 0.02, 0.98)
    return [1.0, learn._logit(physics) - learn._logit(anchor), distance, (300 - lock) / 300]


def fill_pnl(side: str, outcome: str, fill_up: float | None) -> float | None:
    if side not in ("UP", "DOWN") or fill_up is None:
        return None
    fill = fill_up if side == "UP" else 1.0 - fill_up
    if fill < 0.05 or fill > 0.95:
        return None
    cost = learn.fee_cost(fill)
    if cost is None:
        return None
    return (1.0 - cost) if side == outcome else -cost


def reconstruct() -> list[dict[str, Any]]:
    con = cache_db()
    events = con.execute(
        """SELECT e.*, t.payload AS trades, w.payload AS twap
           FROM events e
           LEFT JOIN trades t ON t.window_start=e.window_start
           LEFT JOIN twap w ON w.window_start=e.window_start
           WHERE e.outcome IN ('UP','DOWN') AND e.price_to_beat IS NOT NULL
           ORDER BY e.window_start"""
    ).fetchall()
    con.close()
    built = []
    for index, event in enumerate(events, start=1):
        if index == 1 or index % 5000 == 0 or index == len(events):
            print(f"reconstruyendo {index}/{len(events)}", flush=True)
        start = int(event["window_start"])
        beat = float(event["price_to_beat"])
        tape = json.loads(event["trades"]) if event["trades"] else []
        twap = json.loads(event["twap"]) if event["twap"] else []
        bnc = binance_slice(start, start + 300)
        # Live sigma needs at least 8 minute closes. The window slice alone is too short at the lock.
        bnc_sigma = binance_slice(start, start + 300, lookback=15 * 60)
        source = "polymarket-twap60" if len(twap) >= 8 else ("binance-1s" if len(bnc) >= 30 else None)
        path = [(int(ts), float(price)) for ts, price in twap] if source == "polymarket-twap60" else bnc
        end_price = last_at([[ts, price] for ts, price in path], start + 300) if path else None
        recon = None
        if end_price is not None:
            recon = "UP" if end_price >= beat else "DOWN"
        locks = {}
        for lock in LOCKS:
            stamp = start + lock
            if source == "polymarket-twap60":
                spot = last_at(twap, stamp)
            elif source == "binance-1s":
                spot = twap_avg(bnc, stamp) or last_at([[ts, price] for ts, price in bnc], stamp)
            else:
                spot = None
            spot_point = last_point(twap, stamp) if source == "polymarket-twap60" else last_point([[ts, price] for ts, price in bnc], stamp)
            market_point = last_point(tape, stamp)
            fill_point = market_point or first_after(tape, stamp, FILL_AFTER_S)
            market = None if market_point is None else market_point[1]
            fill_up = None if fill_point is None else fill_point[1]
            # Sigma uses only samples at or before the lock.
            sigma_src = path_until([[ts, price] for ts, price in bnc_sigma], stamp) if bnc_sigma else path_until([[ts, price] for ts, price in path], stamp)
            sigma = sigma_1m(sigma_src)
            p_up = None
            if spot is not None and sigma is not None:
                p_up = server.prob_up(spot, beat, sigma, 300 - lock, spot)
            feats = None
            if p_up is not None and market is not None and spot is not None:
                feats = historical_features(p_up, market, spot, beat, lock)
            leak = False
            if spot_point and spot_point[0] > stamp:
                leak = True
            if market_point and market_point[0] > stamp:
                leak = True
            locks[str(lock)] = {
                "spot": spot,
                "spotTs": None if spot_point is None else spot_point[0],
                "market": market,
                "marketTs": None if market_point is None else market_point[0],
                "fillUp": fill_up,
                "fillTs": None if fill_point is None else fill_point[0],
                "fillWhen": None if fill_point is None else ("at-or-before-lock" if fill_point[0] <= stamp else "within-15s-after-lock"),
                "p_up": p_up,
                "features": feats,
                "verified": bool(feats is not None and fill_up is not None and not leak),
                "leak": leak,
            }
        built.append({
            "window_start": start,
            "beat": beat,
            "final": event["final_price"],
            "outcome": event["outcome"],
            "source": source,
            "recon": recon,
            "locks": locks,
        })
    out = CACHE / "reconstructed.jsonl"
    with out.open("w", encoding="utf-8") as handle:
        for row in built:
            handle.write(json.dumps(row) + "\n")
    print(f"reconstruidas {len(built)}", flush=True)
    return built


def wilson_pack(hits: int, n: int) -> dict[str, Any]:
    lo, hi = learn.wilson(hits, n)
    return {"n": n, "hits": hits, "hitRate": (hits / n) if n else None, "hitLow": lo, "hitHigh": hi}


def pnl_pack(values: list[float]) -> dict[str, Any]:
    mean, lo, hi = learn.mean_ci(values)
    return {"n": len(values), "sum": sum(values) if values else None, "mean": mean, "low": lo, "high": hi}


def side_of(prob: float | None) -> str | None:
    if prob is None:
        return None
    return "UP" if prob >= 0.5 else "DOWN"


def verified_snap(row: dict[str, Any], lock: int) -> dict[str, Any] | None:
    snap = (row.get("locks") or {}).get(str(lock))
    if not snap or not snap.get("verified") or row.get("outcome") not in ("UP", "DOWN"):
        return None
    return snap


def circular_day_blocks(days: list[str], block_days: int, rng: random.Random) -> list[str]:
    """Moving circular block bootstrap: each draw keeps contiguous UTC days."""
    n = len(days)
    if n == 0:
        return []
    length = max(1, min(block_days, n))
    picked: list[str] = []
    while len(picked) < n:
        start = rng.randrange(n)
        for offset in range(length):
            picked.append(days[(start + offset) % n])
            if len(picked) >= n:
                break
    return picked[:n]


def block_bootstrap(day_rows: dict[str, list[tuple[int, float | None]]], seed: int = BOOTSTRAP_SEED) -> dict[str, Any]:
    """Circular block bootstrap over contiguous UTC days. Windows inside a block stay together."""
    days = sorted(day_rows)
    if len(days) < 2:
        return {"days": len(days), "hitLow": None, "hitHigh": None, "pnlLow": None, "pnlHigh": None}
    rng = random.Random(seed)
    hit_rates = []
    pnl_means = []
    for _ in range(BOOTSTRAP_N):
        hits = 0
        bets = 0
        pnls = []
        for day in circular_day_blocks(days, BOOTSTRAP_BLOCK_DAYS, rng):
            for hit, pnl in day_rows[day]:
                bets += 1
                hits += hit
                if pnl is not None:
                    pnls.append(pnl)
        if bets:
            hit_rates.append(hits / bets)
        if pnls:
            pnl_means.append(sum(pnls) / len(pnls))
    hit_rates.sort()
    pnl_means.sort()

    def pct(values: list[float], q: float) -> float | None:
        if not values:
            return None
        index = min(len(values) - 1, max(0, int(round(q * (len(values) - 1)))))
        return values[index]

    return {
        "days": len(days),
        "blockDays": min(BOOTSTRAP_BLOCK_DAYS, len(days)),
        "method": "circular-block-by-utc-day",
        "draws": BOOTSTRAP_N,
        "hitLow": pct(hit_rates, 0.025),
        "hitHigh": pct(hit_rates, 0.975),
        "pnlLow": pct(pnl_means, 0.025),
        "pnlHigh": pct(pnl_means, 0.975),
        "note": "Bootstrap circular por bloques contiguos de días UTC. Se conserva la dependencia temporal dentro del bloque.",
    }


def evaluate_policy(rows: list[dict[str, Any]], lock: int, mode: str, threshold: float) -> dict[str, Any]:
    hits = 0
    bets = 0
    pnls: list[float] = []
    market_hits = 0
    market_n = 0
    market_pnls: list[float] = []
    considered = 0
    by_day: dict[str, list[tuple[int, float | None]]] = {}
    market_by_day: dict[str, list[tuple[int, float | None]]] = {}
    for row in rows:
        snap = verified_snap(row, lock)
        if snap is None:
            continue
        considered += 1
        day = datetime.fromtimestamp(int(row["window_start"]), timezone.utc).strftime("%Y-%m-%d")
        market = snap.get("market")
        fav = side_of(market)
        if fav:
            market_n += 1
            hit = int(fav == row["outcome"])
            market_hits += hit
            pnl = fill_pnl(fav, row["outcome"], snap.get("fillUp"))
            if pnl is not None:
                market_pnls.append(pnl)
            market_by_day.setdefault(day, []).append((hit, pnl))
        p = snap.get("p_learned")
        side = None
        if mode == "always":
            side = side_of(p)
        elif mode == "confidence":
            if p is not None and max(p, 1 - p) >= threshold:
                side = side_of(p)
        elif mode == "edge":
            # Asks históricos no existen. El margen se mide contra el fill verificado, no contra un ask inventado.
            fill = snap.get("fillUp")
            side = learn.side_if_edge(p, fill, None if fill is None else 1.0 - fill, int(snap.get("seen") or 0))
        if side not in ("UP", "DOWN"):
            continue
        bets += 1
        hit = int(side == row["outcome"])
        hits += hit
        pnl = fill_pnl(side, row["outcome"], snap.get("fillUp"))
        if pnl is not None:
            pnls.append(pnl)
        by_day.setdefault(day, []).append((hit, pnl))
    packed = wilson_pack(hits, bets)
    packed.update({
        "lock": lock,
        "mode": mode,
        "threshold": threshold,
        "windows": considered,
        "coverage": (bets / considered) if considered else None,
        "pnl": pnl_pack(pnls),
        "bootstrap": block_bootstrap(by_day),
        "market": wilson_pack(market_hits, market_n),
        "marketCoverage": (market_n / considered) if considered else None,
        "marketPnl": pnl_pack(market_pnls),
        "marketBootstrap": block_bootstrap(market_by_day, seed=BOOTSTRAP_SEED + 1),
        "priceKind": "fill",
    })
    return packed


def fit_through(rows: list[dict[str, Any]], lock: int) -> tuple[list[float], int]:
    weights = learn.blank_weights()
    seen = 0
    for row in rows:
        snap = verified_snap(row, lock)
        if snap is None or snap.get("features") is None or snap.get("market") is None:
            continue
        weights = learn.update(weights, snap["features"], snap["market"], 1.0 if row["outcome"] == "UP" else 0.0, seen)
        seen += 1
    return weights, seen


def predict_frozen(rows: list[dict[str, Any]], lock: int, weights: list[float], seen: int) -> list[dict[str, Any]]:
    """Score each window with fixed weights. The holdout outcome is not used to update."""
    out = []
    for row in rows:
        snap = (row.get("locks") or {}).get(str(lock))
        item = dict(row)
        locks = dict(row.get("locks") or {})
        if snap and snap.get("verified") and snap.get("features") and snap.get("market") is not None:
            updated = dict(snap)
            updated["p_learned"] = learn.predict(weights, snap["features"], snap["market"], seen)
            updated["seen"] = seen
            locks[str(lock)] = updated
        item["locks"] = locks
        out.append(item)
    return out


def walk_forward(rows: list[dict[str, Any]], lock: int, weights: list[float] | None = None, seen: int = 0) -> list[dict[str, Any]]:
    weights = list(weights) if weights is not None else learn.blank_weights()
    out = []
    for row in rows:
        snap = (row.get("locks") or {}).get(str(lock))
        item = dict(row)
        locks = dict(row.get("locks") or {})
        if snap and snap.get("verified") and snap.get("features") and snap.get("market") is not None:
            feats = snap["features"]
            market = snap["market"]
            p = learn.predict(weights, feats, market, seen)
            updated = dict(snap)
            updated["p_learned"] = p
            updated["seen"] = seen
            locks[str(lock)] = updated
            outcome_up = 1.0 if row["outcome"] == "UP" else 0.0
            weights = learn.update(weights, feats, market, outcome_up, seen)
            seen += 1
        item["locks"] = locks
        out.append(item)
    return out


def choose_policy(validation: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    candidates = []
    for lock, rows in validation.items():
        candidates.append(evaluate_policy(rows, lock, "edge", 0.0))
        candidates.append(evaluate_policy(rows, lock, "always", 0.0))
        # edge uses verified fills, not reconstructed asks.
        for threshold in (0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85, 0.90):
            candidates.append(evaluate_policy(rows, lock, "confidence", threshold))
    viable = [item for item in candidates if (item.get("pnl") or {}).get("n", 0) >= 40 and item["pnl"]["mean"] is not None]
    if not viable:
        return {"lock": 90, "mode": "edge", "threshold": 0.0, "reason": "sin muestra"}
    # Real edge: mean P&L after fees. Hit rate is not the ranking key.
    viable.sort(key=lambda item: (item["pnl"]["mean"], item["pnl"]["n"]), reverse=True)
    best = viable[0]
    return {
        "lock": best["lock"],
        "mode": best["mode"],
        "threshold": best["threshold"],
        "validationMeanPnl": best["pnl"]["mean"],
        "reason": "mayor P&L medio tras comisión en la validación walk-forward, con al menos 40 apuestas",
    }


def period_bounds(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"n": 0, "from": None, "to": None}
    start = int(rows[0]["window_start"])
    end = int(rows[-1]["window_start"])
    return {
        "n": len(rows),
        "from": datetime.fromtimestamp(start, timezone.utc).isoformat(timespec="seconds"),
        "to": datetime.fromtimestamp(end, timezone.utc).isoformat(timespec="seconds"),
        "fromWindow": start,
        "toWindow": end,
    }


def split_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    n = len(rows)
    train_end = int(n * TRAIN_SHARE)
    valid_end = int(n * (TRAIN_SHARE + VALID_SHARE))
    return rows[:train_end], rows[train_end:valid_end], rows[valid_end:]


def model_digest(payload: dict[str, Any]) -> str:
    body = {key: payload[key] for key in payload if key != "sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def train(rows: list[dict[str, Any]]) -> dict[str, Any]:
    usable = [row for row in rows if row.get("outcome") in ("UP", "DOWN")]
    if not usable:
        raise RuntimeError("no hay ventanas reconstruidas")
    usable.sort(key=lambda row: int(row["window_start"]))
    train_rows, valid_rows, hold_rows = split_rows(usable)
    # Walk-forward predictions are produced separately per lock, using only earlier windows.
    scored: dict[int, list[dict[str, Any]]] = {}
    for lock in LOCKS:
        scored[lock] = walk_forward(usable, lock)
    train_cut = int(train_rows[-1]["window_start"]) if train_rows else 0
    valid_cut = int(valid_rows[-1]["window_start"]) if valid_rows else train_cut
    validation = {lock: [row for row in scored[lock] if train_cut < row["window_start"] <= valid_cut] for lock in LOCKS}
    holdout = {lock: [row for row in scored[lock] if row["window_start"] > valid_cut] for lock in LOCKS}
    training = {lock: [row for row in scored[lock] if row["window_start"] <= train_cut] for lock in LOCKS}
    if hold_rows and valid_rows and int(hold_rows[0]["window_start"]) <= int(valid_rows[-1]["window_start"]):
        raise RuntimeError("el holdout se solapa con la validación")
    # Hyperparameters, threshold, lock second and abstain policy are chosen on validation only.
    policy = choose_policy(validation)
    lock = int(policy["lock"])
    verified = {str(item): sum(1 for row in usable if verified_snap(row, item)) for item in LOCKS}
    missing_market = {str(item): sum(1 for row in usable if ((row.get("locks") or {}).get(str(item)) or {}).get("market") is None) for item in LOCKS}
    leaks = sum(1 for row in usable for snap in (row.get("locks") or {}).values() if snap and snap.get("leak"))
    report = {
        "generatedAt": utc_now(),
        "windowsReconstructed": len(usable),
        "verifiedByLock": verified,
        "missingMarketByLock": missing_market,
        "leakCount": leaks,
        "periods": {
            "train": period_bounds(train_rows),
            "validation": period_bounds(valid_rows),
            "holdout": period_bounds(hold_rows),
        },
        "policy": policy,
        "train": {},
        "validation": {},
        "holdout": {},
        "sources": {},
    }
    for split_name, split in (("train", training), ("validation", validation), ("holdout", holdout)):
        block = {"byLock": {}, "chosen": evaluate_policy(split[lock], lock, policy["mode"], float(policy["threshold"]))}
        for item_lock in LOCKS:
            always = evaluate_policy(split[item_lock], item_lock, "always", 0.0)
            block["byLock"][str(item_lock)] = {
                "always": always,
                "edge": evaluate_policy(split[item_lock], item_lock, "edge", 0.0),
                "marketFavorite": always["market"],
                "marketBootstrap": always["marketBootstrap"],
                "verified": always["windows"],
            }
        report[split_name] = block
    pre_holdout = [row for row in usable if int(row["window_start"]) <= valid_cut]
    hold_raw = [row for row in usable if int(row["window_start"]) > valid_cut]
    pretrained_weights, pretrained_seen = fit_through(pre_holdout, lock)
    cold_frozen = predict_frozen(hold_raw, lock, learn.blank_weights(), 0)
    cold_walk = walk_forward(hold_raw, lock)
    v111_frozen = predict_frozen(hold_raw, lock, pretrained_weights, pretrained_seen)
    v111_walk = holdout[lock]
    mode = policy["mode"]
    threshold = float(policy["threshold"])
    report["holdoutComparison"] = {
        "holdoutUsedForSelection": False,
        "selectionSplit": "validation",
        "evaluatedOnce": True,
        "policy": policy,
        "v110ColdStartFrozen": evaluate_policy(cold_frozen, lock, mode, threshold),
        "v110ColdStartWalkForward": evaluate_policy(cold_walk, lock, mode, threshold),
        "v111PretrainedFrozen": evaluate_policy(v111_frozen, lock, mode, threshold),
        "v111WalkForward": evaluate_policy(v111_walk, lock, mode, threshold),
        "note": "El holdout no elige hiperparámetros, umbral, segundo de bloqueo ni política de abstención. Esas decisiones salen solo de la validación. Después se evalúa una vez el mismo holdout: v1.10 en frío, v1.11 preentrenado y el favorito del mercado, con P&L tras comisión sobre fills verificados.",
    }
    # Match rates against the official resolution.
    both = [row for row in usable if row.get("recon") in ("UP", "DOWN")]
    twap_rows = [row for row in both if row.get("source") == "polymarket-twap60"]
    bnc_rows = [row for row in both if row.get("source") == "binance-1s"]
    def match(sample: list[dict[str, Any]]) -> dict[str, Any]:
        hits = sum(1 for row in sample if row["recon"] == row["outcome"])
        return wilson_pack(hits, len(sample))
    report["sources"] = {
        "officialWindows": len(usable),
        "withPath": len(both),
        "twapMatch": match(twap_rows),
        "binanceMatch": match(bnc_rows),
        "twapWindows": len(twap_rows),
        "binanceWindows": len(bnc_rows),
        "missingMarketAt90": missing_market.get("90"),
        "verifiedAt90": verified.get("90"),
    }
    # Leakage checks: every stored feature timestamp is the lock itself, and the
    # reconstruction never reads final_price. Count windows whose trade tape or
    # path would have required a future point; reconstruct() already filters them.
    report["leakage"] = {
        "featureUsesOutcome": False,
        "featureUsesFinalPrice": False,
        "locksUseOnlyPastPoints": leaks == 0,
        "leakCount": leaks,
        "missingMarketFilledWithHalf": False,
        "asksInvented": False,
        "holdoutExcludedFromPolicyChoice": True,
        "holdoutUsedForHyperparameters": False,
        "holdoutUsedForThreshold": False,
        "holdoutUsedForLockTime": False,
        "holdoutUsedForAbstainPolicy": False,
        "holdoutEvaluatedOnce": True,
        "features": {
            "physicsMinusMarket": "p_up del modelo físico con spot y sigma solo hasta el segundo de bloqueo, menos la probabilidad del último trade con timestamp <= bloqueo.",
            "distance": "spot del último punto de precio con timestamp <= bloqueo, contra el price to beat oficial ya publicado al abrir.",
            "timeRemaining": "(300 - segundo de bloqueo) / 300. No usa el resultado.",
            "marketProbability": "último trade del token Up con timestamp <= bloqueo. Si falta, la ventana se excluye; no se rellena con 0.5.",
        },
        "note": "La predicción de cada ventana usa pesos entrenados solo con ventanas anteriores. El holdout no elige hiperparámetros, umbral, segundo de bloqueo ni política de abstención. Esas decisiones se toman en train/validación y el holdout se evalúa una sola vez.",
    }
    # Ship weights after the full verified history, including the holdout, so a clone starts learned.
    # Holdout metrics above were computed before this final pass updated those windows.
    weights = learn.blank_weights()
    seen = 0
    trained_through = None
    for row in scored[lock]:
        snap = verified_snap(row, lock)
        if snap is None or snap.get("features") is None or snap.get("market") is None:
            continue
        weights = learn.update(weights, snap["features"], snap["market"], 1.0 if row["outcome"] == "UP" else 0.0, seen)
        seen += 1
        trained_through = row["window_start"]
    pretrained = {
        "version": "1.11",
        "algorithmVersion": "residuo-sobre-mercado/1.11",
        "modelName": learn.MODEL_NAME,
        "trainedAt": utc_now(),
        "weights": weights,
        "windowsLearned": seen,
        "windowsUsed": seen,
        "trainedThrough": trained_through,
        "commitSecond": lock,
        "policy": policy,
        "featureCount": learn.FEATURE_COUNT,
        "periods": report["periods"],
        "sources": {
            "resolution": "Gamma eventMetadata.priceToBeat y finalPrice",
            "btcPath": "Polymarket price-history TWAP60 cuando existe; si no, Binance BTCUSDT 1s como respaldo documentado",
            "marketProbability": "data-api.polymarket.com/v2/trades, último fill del token Up en o antes del bloqueo",
            "pnlPrice": "fill verificado, no ask ni libro",
        },
        "note": "Pesos del residuo sobre el mercado tras el walk-forward histórico. El aprendizaje en vivo sigue desde aquí.",
    }
    pretrained["sha256"] = model_digest(pretrained)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    MODEL_PATH.write_text(json.dumps(pretrained, indent=2) + "\n", encoding="utf-8")
    (ROOT / "model" / "pretrained.sha256").write_text(pretrained["sha256"] + "\n", encoding="utf-8")
    METRICS_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"policy": policy, "holdoutChosen": report["holdout"]["chosen"], "holdoutComparison": report["holdoutComparison"], "sources": report["sources"]}, indent=2), flush=True)
    return report


def require_complete_downloads() -> None:
    """Refuse to train on a partial first batch. The shipped model waits for the full set."""
    con = cache_db()
    need = con.execute(
        """SELECT COUNT(*) FROM events
           WHERE price_to_beat IS NOT NULL AND outcome IN ('UP','DOWN') AND condition_id IS NOT NULL"""
    ).fetchone()[0]
    have = con.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
    twap_need = con.execute(
        """SELECT COUNT(*) FROM events
           WHERE outcome IN ('UP','DOWN') AND window_start >= (SELECT MAX(window_start) - 29*86400 FROM events)"""
    ).fetchone()[0]
    twap_have = con.execute("SELECT COUNT(*) FROM twap").fetchone()[0]
    bounds = con.execute("SELECT MIN(window_start), MAX(window_start) FROM events WHERE price_to_beat IS NOT NULL").fetchone()
    days_need = 0
    if bounds and bounds[0] is not None:
        start_day = int(bounds[0]) - (int(bounds[0]) % 86400)
        end_day = int(bounds[1]) - (int(bounds[1]) % 86400)
        days_need = ((end_day - start_day) // 86400) + 1
    days_have = con.execute("SELECT COUNT(*) FROM binance_day").fetchone()[0]
    con.close()
    missing = []
    if have < need:
        missing.append(f"trades {have}/{need}")
    if twap_have < twap_need:
        missing.append(f"twap {twap_have}/{twap_need}")
    if days_have < days_need:
        missing.append(f"binance {days_have}/{days_need}")
    if missing:
        raise RuntimeError("descarga incompleta, no se entrena un lote parcial: " + ", ".join(missing))
    print(f"descarga completa: trades {have}, twap {twap_have}, binance {days_have}", flush=True)


def main() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    download_events()
    download_trades()
    download_twap()
    download_binance()
    require_complete_downloads()
    rows = reconstruct()
    train(rows)


if __name__ == "__main__":
    main()
