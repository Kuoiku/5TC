#!/usr/bin/env python3
"""5TC server: static app, public-data proxies, comments, private usage metrics."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.message import EmailMessage
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
import gzip

import decide
import learn
import learn_cycle
import shadow

def load_env_file(path: Path | None = None) -> None:
    """Load .env next to this file. Existing environment variables win."""
    env_path = path or (Path(__file__).resolve().parent / ".env")
    try:
        text = env_path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or key in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[key] = value

load_env_file()

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.environ.get("FIVETC_DB_PATH", str(DATA_DIR / "5tc.sqlite3"))).resolve()
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("PORT", "8000"))
HOST = os.environ.get("HOST", "127.0.0.1")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
ADMIN_SECRET = os.environ.get("ADMIN_SESSION_SECRET", "")
ADMIN_SESSION_VERSION = os.environ.get("ADMIN_SESSION_VERSION", "1")
SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USER)
SMTP_TO = os.environ.get("SMTP_TO", "privacyarias@proton.me")
SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "1").lower() not in ("0", "false", "no")
SMTP_USE_SSL = os.environ.get("SMTP_USE_SSL", "0").lower() in ("1", "true", "yes")
APP_VERSION = "2.7.1"
PAPER_STATS_TOKEN = os.environ.get("PAPER_STATS_TOKEN", "")
ALLOWED_HOSTS = {x.strip().lower() for x in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if x.strip()}
ALLOW_ANY_HOST = os.environ.get("ALLOW_ANY_HOST", "0").lower() in ("1", "true", "yes")
CACHE: dict[str, tuple[float, Any]] = {}
CACHE_LOCK = threading.Lock()
INFLIGHT: dict[str, threading.Event] = {}
INFLIGHT_LOCK = threading.Lock()
RATE_LOCK = threading.Lock()
COMMENT_ATTEMPTS: dict[str, list[float]] = {}
LOGIN_ATTEMPTS: dict[str, list[float]] = {}
LOGIN_LOCK_SECONDS = 900
LOGIN_MAX_ATTEMPTS = 5
MIN_ADMIN_SECRET_LEN = 32
TRUST_PROXY = os.environ.get("TRUST_PROXY", "0").lower() in ("1", "true", "yes")
TWAP_LOCK = threading.Lock()
TWAP_SAMPLES: list[tuple[int, float]] = []
PAPER_LOCK = threading.Lock()
EMAIL_QUEUE_LOCK = threading.Lock()
GDELT_LOCK = threading.Lock()
GDELT_BACKOFF_UNTIL = 0.0
GDELT_BACKOFF_SECONDS = 60.0
MACRO_BACKOFF_UNTIL = 0.0
NEWS_FETCH_LOCK = threading.Lock()
NEWS_FETCHING = False
TWAP_REFRESH_LOCK = threading.Lock()
TWAP_REFRESHING = False
COLLECTOR_OWNER = f"{os.getpid()}-{secrets.token_hex(4)}"
COLLECTOR_LEASE_S = 8.0


def utc_iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time(), timezone.utc).isoformat(timespec="seconds")


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=10000")
    return con


@contextmanager
def database():
    con = db()
    try:
        with con:
            yield con
    finally:
        con.close()


def initialize_db() -> None:
    with database() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS page_views (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_page_views_day ON page_views(day)")
        con.execute("""CREATE TABLE IF NOT EXISTS unique_visitors (
            day TEXT NOT NULL,
            visitor_hash TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            PRIMARY KEY(day, visitor_hash)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL,
            created_at TEXT NOT NULL,
            email_sent INTEGER NOT NULL DEFAULT 0
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS window_log (
            window_start INTEGER PRIMARY KEY,
            recorded_at TEXT NOT NULL,
            strike REAL,
            strike_source TEXT NOT NULL,
            spot REAL,
            p_up REAL,
            ask_up REAL,
            ask_down REAL,
            candidate TEXT,
            decision TEXT NOT NULL,
            outcome TEXT,
            resolved_at TEXT,
            resolution_source TEXT
        )""")
        for column, decl in (
            ("bid_up", "REAL"),
            ("bid_down", "REAL"),
            ("price_to_beat", "REAL"),
            ("final_price", "REAL"),
            ("spread_up", "REAL"),
        ):
            present = {row[1] for row in con.execute("PRAGMA table_info(window_log)")}
            if column not in present:
                con.execute(f"ALTER TABLE window_log ADD COLUMN {column} {decl}")
        con.execute("""CREATE TABLE IF NOT EXISTS paper_cron (
            id INTEGER PRIMARY KEY,
            last_run_at TEXT NOT NULL,
            last_window INTEGER,
            runs INTEGER NOT NULL DEFAULT 0
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS paper_milestones (
            milestone INTEGER PRIMARY KEY,
            sent_at TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TEXT,
            sending_at TEXT,
            last_error TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS model_state (
            id INTEGER PRIMARY KEY,
            weights TEXT NOT NULL,
            windows_learned INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS model_forecast (
            window_start INTEGER PRIMARY KEY,
            predicted_at TEXT NOT NULL,
            p_learned REAL NOT NULL,
            p_market REAL,
            features TEXT NOT NULL,
            ask_up REAL,
            ask_down REAL,
            outcome TEXT,
            learned_at TEXT
        )""")
        for column, decl in (
            ("locked", "INTEGER NOT NULL DEFAULT 0"),
            ("decision_elapsed", "REAL"),
            ("confidence", "REAL"),
            ("live_price", "REAL"),
            ("features", "TEXT"),
            ("shadow_side", "TEXT"),
            ("early_lock", "INTEGER NOT NULL DEFAULT 0"),
        ):
            present = {row[1] for row in con.execute("PRAGMA table_info(window_log)")}
            if column not in present:
                con.execute(f"ALTER TABLE window_log ADD COLUMN {column} {decl}")
        con.execute("""CREATE TABLE IF NOT EXISTS window_tick (
            window_start INTEGER NOT NULL,
            elapsed REAL NOT NULL,
            captured_at TEXT NOT NULL,
            live_price REAL,
            price_to_beat REAL,
            p_up REAL,
            p_market REAL,
            ask_up REAL,
            ask_down REAL,
            side TEXT,
            shadow_side TEXT,
            PRIMARY KEY (window_start, elapsed)
        )""")
        tick_cols = {row[1] for row in con.execute("PRAGMA table_info(window_tick)")}
        if "shadow_side" not in tick_cols:
            con.execute("ALTER TABLE window_tick ADD COLUMN shadow_side TEXT")
        _backfill_shadow(con)
        con.execute("""CREATE TABLE IF NOT EXISTS window_postmortem (
            window_start INTEGER PRIMARY KEY,
            created_at TEXT NOT NULL,
            verdict TEXT NOT NULL,
            why TEXT NOT NULL,
            payload TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS learn_cycle (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            windows_analyzed INTEGER NOT NULL,
            accepted INTEGER NOT NULL,
            reason TEXT NOT NULL,
            payload TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS model_version (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            weights TEXT NOT NULL,
            windows_learned INTEGER NOT NULL,
            accepted INTEGER NOT NULL,
            cycle_id INTEGER
        )""")
        model_cols = {row[1] for row in con.execute("PRAGMA table_info(model_state)")}
        if "low_conviction_blend" not in model_cols:
            con.execute("ALTER TABLE model_state ADD COLUMN low_conviction_blend INTEGER NOT NULL DEFAULT 0")
        version_cols = {row[1] for row in con.execute("PRAGMA table_info(model_version)")}
        if "low_conviction_blend" not in version_cols:
            con.execute("ALTER TABLE model_version ADD COLUMN low_conviction_blend INTEGER NOT NULL DEFAULT 0")
        con.execute("""CREATE TABLE IF NOT EXISTS learn_state (
            id INTEGER PRIMARY KEY,
            analyzed_through INTEGER,
            first_cycle_done INTEGER NOT NULL DEFAULT 0,
            active_version INTEGER
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS timing_state (
            id INTEGER PRIMARY KEY,
            commit_second INTEGER NOT NULL,
            samples INTEGER NOT NULL DEFAULT 0,
            reason TEXT,
            updated_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS collector_lease (
            id INTEGER PRIMARY KEY,
            owner TEXT NOT NULL,
            heartbeat_at REAL NOT NULL
        )""")
        con.execute("INSERT OR IGNORE INTO collector_lease(id, owner, heartbeat_at) VALUES (1, '', 0)")
        present = {row[1] for row in con.execute("PRAGMA table_info(window_log)")}
        if "missed" not in present:
            con.execute("ALTER TABLE window_log ADD COLUMN missed INTEGER NOT NULL DEFAULT 0")
        con.execute("""CREATE TABLE IF NOT EXISTS book_snap (
            window_start INTEGER NOT NULL,
            elapsed REAL NOT NULL,
            captured_at TEXT NOT NULL,
            up_bids TEXT,
            up_asks TEXT,
            down_bids TEXT,
            down_asks TEXT,
            PRIMARY KEY (window_start, elapsed)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS shadow_log (
            window_start INTEGER PRIMARY KEY,
            captured_at TEXT NOT NULL,
            p_twap REAL,
            twap_side TEXT,
            cross_note TEXT,
            cross_side TEXT,
            latency_ask_up REAL,
            latency_ask_down REAL,
            outcome TEXT
        )""")
        con.execute(
            """UPDATE shadow_log SET outcome=(
                   SELECT outcome FROM window_log WHERE window_log.window_start=shadow_log.window_start
               )
               WHERE outcome IS NULL"""
        )
        seed_pretrained(con)


def visitor_salt() -> bytes:
    salt_file = DATA_DIR / ".visitor_salt"
    if not salt_file.exists():
        try:
            salt_file.write_bytes(secrets.token_bytes(32))
            try:
                salt_file.chmod(0o600)
            except OSError:
                pass
        except FileExistsError:
            pass
    return salt_file.read_bytes()


def _fresh_cache(key: str, ttl: int):
    now = time.time()
    with CACHE_LOCK:
        hit = CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    return None


def _stale_copy(key: str, stale_ttl: int | None):
    if not stale_ttl:
        return None
    now = time.time()
    with CACHE_LOCK:
        hit = CACHE.get(key)
    if not hit or now - hit[0] >= stale_ttl:
        return None
    value = hit[1]
    if isinstance(value, dict):
        return {**value, "stale": True}
    return value


def cached(key: str, ttl: int, loader, stale_ttl: int | None = None):
    """Cache con una sola petición en vuelo. Un error no se guarda como dato bueno."""
    hit = _fresh_cache(key, ttl)
    if hit is not None:
        return hit
    leader = False
    with INFLIGHT_LOCK:
        event = INFLIGHT.get(key)
        if event is None:
            event = threading.Event()
            INFLIGHT[key] = event
            leader = True
    if not leader:
        event.wait(timeout=12)
        hit = _fresh_cache(key, ttl)
        if hit is not None:
            return hit
        stale = _stale_copy(key, stale_ttl)
        if stale is not None:
            return stale
        raise TimeoutError("sin datos")
    try:
        value = loader()
        with CACHE_LOCK:
            CACHE[key] = (time.time(), value)
        return value
    except Exception:
        stale = _stale_copy(key, stale_ttl)
        if stale is not None:
            return stale
        raise
    finally:
        if leader:
            with INFLIGHT_LOCK:
                if INFLIGHT.get(key) is event:
                    INFLIGHT.pop(key, None)
            event.set()


def binance_futures(path: str) -> Any:
    last_error: Exception | None = None
    for host in ("https://fapi.binance.com", "https://www.binance.com"):
        try:
            return http_json(host + path, timeout=8)
        except Exception as exc:
            last_error = exc
    raise last_error or RuntimeError("Futuros no disponibles")


HTTP_TIMEOUT_S = 4.0
HTTP_RETRIES = 3


def _http_json_once(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={
        "User-Agent": "5TC-BTC-Decision-Desk/1.11 (+public market-data client)",
        "Accept": "application/json, text/plain;q=0.9, */*;q=0.8",
    })
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read(4_000_000)
            box["value"] = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=worker, name="http-json", daemon=True)
    thread.start()
    thread.join(timeout + 0.6)
    if thread.is_alive():
        raise TimeoutError("la petición no terminó a tiempo")
    if "error" in box:
        raise box["error"]
    return box.get("value")


def http_json(url: str, timeout: int = 4) -> Any:
    """Short timeout, a hard deadline, and fast retries. A hung handshake cannot stall the collector."""
    budget = float(timeout) if timeout > HTTP_TIMEOUT_S else min(float(timeout), HTTP_TIMEOUT_S)
    last: Exception | None = None
    for attempt in range(HTTP_RETRIES):
        try:
            return _http_json_once(url, budget)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code < 500 and exc.code != 429:
                raise
        except Exception as exc:
            last = exc
        time.sleep(0.12 * (attempt + 1))
    raise last or RuntimeError("sin respuesta")


def _gdelt_news_blocking() -> dict[str, Any]:
    global GDELT_BACKOFF_UNTIL, GDELT_BACKOFF_SECONDS

    def load():
        global GDELT_BACKOFF_UNTIL, GDELT_BACKOFF_SECONDS
        query = '(bitcoin OR BTC OR "bitcoin ETF" OR "crypto regulation")'
        params = urllib.parse.urlencode({
            "query": query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": 18,
            "sort": "datedesc",
        })
        try:
            data = http_json("https://api.gdeltproject.org/api/v2/doc/doc?" + params, timeout=12)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                with GDELT_LOCK:
                    GDELT_BACKOFF_SECONDS = min(900.0, max(60.0, GDELT_BACKOFF_SECONDS * 2))
                    GDELT_BACKOFF_UNTIL = time.time() + GDELT_BACKOFF_SECONDS
            raise
        with GDELT_LOCK:
            GDELT_BACKOFF_SECONDS = 60.0
            GDELT_BACKOFF_UNTIL = 0.0
        articles = []
        for item in data.get("articles", []):
            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            if not title or not url.startswith(("https://", "http://")):
                continue
            articles.append({
                "title": title[:350], "url": url[:1800],
                "domain": str(item.get("domain") or "")[:120],
                "seendate": str(item.get("seendate") or "")[:30],
                "sourcecountry": str(item.get("sourcecountry") or "")[:20],
                "language": str(item.get("language") or "")[:20],
            })
        return {"articles": articles, "provider": "GDELT DOC 2.0", "retrieved_at": utc_iso()}
    try:
        return cached("news:bitcoin", 300, load, stale_ttl=3600)
    except Exception:
        failed = {
            "articles": [],
            "provider": "GDELT DOC 2.0",
            "note": "GDELT no respondió. No se inventan titulares.",
            "retrieved_at": utc_iso(),
        }
        with CACHE_LOCK:
            CACHE["news:bitcoin"] = (time.time(), failed)
        return failed


def gdelt_news() -> dict[str, Any]:
    """Return cached news immediately. A cold GDELT wait must not block the desk."""
    hit = _fresh_cache("news:bitcoin", 300)
    if hit is not None:
        return hit
    now = time.time()
    with GDELT_LOCK:
        blocked_until = GDELT_BACKOFF_UNTIL
    stale = _stale_copy("news:bitcoin", 3600)
    if now < blocked_until:
        if stale is not None:
            return {**stale, "backoff": True, "note": "GDELT pidió esperar. Se muestra el último resultado válido."}
        return {
            "articles": [],
            "provider": "GDELT DOC 2.0",
            "backoff": True,
            "note": "GDELT está limitando consultas. No se inventan titulares.",
            "retrieved_at": utc_iso(),
        }
    global NEWS_FETCHING
    with NEWS_FETCH_LOCK:
        start = not NEWS_FETCHING
        if start:
            NEWS_FETCHING = True
    if start:
        def worker():
            global NEWS_FETCHING
            try:
                _gdelt_news_blocking()
            finally:
                with NEWS_FETCH_LOCK:
                    NEWS_FETCHING = False
        threading.Thread(target=worker, name="gdelt-news", daemon=True).start()
    if stale is not None:
        return {**stale, "stale": True, "pending": True, "note": "GDELT se está actualizando. Se muestra el último resultado válido."}
    return {
        "articles": [],
        "provider": "GDELT DOC 2.0",
        "pending": True,
        "note": "GDELT se está consultando. No se inventan titulares.",
        "retrieved_at": utc_iso(),
    }


def macro_calendar() -> dict[str, Any]:
    global MACRO_BACKOFF_UNTIL
    if time.time() < MACRO_BACKOFF_UNTIL:
        stale = _stale_copy("macro:usd", 6 * 3600)
        if stale is not None:
            return {**stale, "backoff": True}
        return {
            "events": [],
            "source": None,
            "empty": True,
            "note": "El calendario está en pausa por límite de consultas. No se inventan eventos.",
            "retrieved_at": utc_iso(),
        }

    def load():
        global MACRO_BACKOFF_UNTIL
        today = datetime.now(timezone.utc).date()
        start = today.fromordinal(today.toordinal() - 1).isoformat()
        end = today.fromordinal(today.toordinal() + 8).isoformat()
        url = "https://xoomar.com/api/markets/calendar?" + urllib.parse.urlencode({
            "importance": "high,med",
            "from": start,
            "to": end,
        })
        try:
            payload = http_json(url, timeout=10)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                MACRO_BACKOFF_UNTIL = time.time() + 180
            raise
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ValueError("Calendario no válido")
        events = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            name = str(item.get("eventName") or "").strip()
            when = str(item.get("scheduledAt") or "").strip()
            if not name or not when:
                continue
            events.append({
                "name": name[:160],
                "scheduledAt": when[:40],
                "importance": str(item.get("importance") or "")[:12],
                "source": str(item.get("source") or "")[:24],
                "previous": None if item.get("previous") in (None, "") else str(item.get("previous"))[:40],
                "actual": None if item.get("actual") in (None, "") else str(item.get("actual"))[:40],
                "unit": None if item.get("unit") in (None, "") else str(item.get("unit"))[:80],
            })
        events.sort(key=lambda row: row["scheduledAt"])
        return {
            "events": events[:24],
            "source": "XOOMAR · calendarios de agencias de EE. UU.",
            "empty": len(events) == 0,
            "note": "Sin eventos en la ventana consultada." if not events else "Horarios de la fuente. El pronóstico de consenso no viene incluido.",
            "nextReleaseAt": payload.get("nextReleaseAt"),
            "retrieved_at": utc_iso(),
        }

    try:
        return cached("macro:usd", 600, load, stale_ttl=6 * 3600)
    except Exception:
        return {
            "events": [],
            "source": None,
            "empty": True,
            "note": "Calendario macro no disponible. No se inventan eventos.",
            "retrieved_at": utc_iso(),
        }


def futures_context() -> dict[str, Any]:
    def load():
        premium = binance_futures("/fapi/v1/premiumIndex?symbol=BTCUSDT")
        oi = binance_futures("/fapi/v1/openInterest?symbol=BTCUSDT")
        return {"premium": premium, "openInterest": oi, "retrieved_at": utc_iso()}
    return cached("futures:btc", 45, load, stale_ttl=180)


def fear_greed() -> dict[str, Any]:
    def load():
        return http_json("https://api.alternative.me/fng/?limit=1&format=json")
    return cached("fear-greed", 300, load, stale_ttl=900)


def parse_json_array(value: Any) -> list:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            result = json.loads(value)
            return result if isinstance(result, list) else []
        except (json.JSONDecodeError, TypeError):
            return []
    return []


def quote_from_book(data: dict[str, Any]) -> dict[str, float | None]:
    """Mejor bid = máximo precio; mejor ask = mínimo. El orden del libro no importa."""
    def best(levels: Any, pick_max: bool) -> tuple[float | None, float | None]:
        parsed: list[tuple[float, float]] = []
        for level in levels or []:
            if not isinstance(level, dict):
                continue
            price = _as_float(level.get("price"))
            size = _as_float(level.get("size", level.get("quantity")))
            if price is None or price <= 0:
                continue
            parsed.append((price, 0.0 if size is None or size < 0 else size))
        if not parsed:
            return None, None
        price, size = (max if pick_max else min)(parsed, key=lambda item: item[0])
        return price, size

    bid, bid_size = best(data.get("bids") if isinstance(data, dict) else None, True)
    ask, ask_size = best(data.get("asks") if isinstance(data, dict) else None, False)
    return {"bid": bid, "bidSize": bid_size, "ask": ask, "askSize": ask_size}


def clob_quote(token_id: str) -> dict[str, float | None]:
    data = http_json("https://clob.polymarket.com/book?" + urllib.parse.urlencode({"token_id": token_id}), timeout=8)
    if not isinstance(data, dict):
        raise ValueError("Libro CLOB no válido")
    return quote_from_book(data)


def gamma_events(slug: str) -> list:
    # Gamma cachea hasta 5 minutos. El parámetro variable evita servir una barrera vieja.
    url = "https://gamma-api.polymarket.com/events?" + urllib.parse.urlencode({
        "slug": slug,
        "_": str(int(time.time() * 1000)),
    })
    payload = http_json(url, timeout=8)
    return payload if isinstance(payload, list) else []


def _iso_z(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def polymarket_live_twap(start: int) -> dict[str, Any]:
    """Last Chainlink TWAP60 point from the same public history Polymarket loads."""
    def load():
        query = urllib.parse.urlencode({
            "symbol": "BTC",
            "eventStartTime": _iso_z(start),
            "twapEnabled": "true",
            "historySeed": "true",
            "twapLookbackSeconds": "60",
            "variant": "fiveminute",
            "endDate": _iso_z(start + 300),
        })
        price = None
        stamp = None
        stale = False
        source = "polymarket-price-history-twap60"
        try:
            payload = http_json("https://polymarket.com/api/crypto/price-history?" + query, timeout=8)
            if isinstance(payload, list) and payload and isinstance(payload[-1], dict):
                price = _btc_price(payload[-1].get("value"))
                stamp = payload[-1].get("timestamp")
        except Exception:
            price = None
        if price is None:
            previous_query = urllib.parse.urlencode({
                "symbol": "BTC",
                "eventStartTime": _iso_z(start - 300),
                "twapEnabled": "true",
                "historySeed": "true",
                "twapLookbackSeconds": "60",
                "variant": "fiveminute",
                "endDate": _iso_z(start),
            })
            try:
                previous = http_json("https://polymarket.com/api/crypto/price-history?" + previous_query, timeout=8)
                if isinstance(previous, list) and previous and isinstance(previous[-1], dict):
                    price = _btc_price(previous[-1].get("value"))
                    stamp = previous[-1].get("timestamp")
                    stale = price is not None
                    source = "polymarket-price-history-twap60-previous"
            except Exception:
                price = None
        open_price = None
        try:
            opened = http_json(
                "https://polymarket.com/api/crypto/crypto-price?" + urllib.parse.urlencode({
                    "symbol": "BTC",
                    "eventStartTime": _iso_z(start),
                    "variant": "fiveminute",
                    "endDate": _iso_z(start + 300),
                    "twapEnabled": "true",
                    "twapLookbackSeconds": "60",
                }),
                timeout=8,
            )
            if isinstance(opened, dict):
                open_price = _btc_price(opened.get("openPrice"))
        except Exception:
            open_price = None
        if price is None and open_price is None:
            raise ValueError("Polymarket no devolvió el historial TWAP")
        return {
            "price": price,
            "timestamp": stamp,
            "openPrice": open_price,
            "stale": stale,
            "source": source,
            "retrieved_at": utc_iso(),
        }
    return cached("poly-twap:" + str(start), 1, load, stale_ttl=4)


def official_window(start: int) -> dict[str, Any]:
    def load():
        events = gamma_events("btc-updown-5m-" + str(start))
        meta = {}
        if events and isinstance(events[0], dict):
            raw = events[0].get("eventMetadata") or {}
            if isinstance(raw, dict):
                meta = raw
        beat = _btc_price(meta.get("priceToBeat"))
        final = _btc_price(meta.get("finalPrice"))
        source = "gamma-priceToBeat" if beat is not None else None
        if beat is None:
            previous = gamma_events("btc-updown-5m-" + str(start - 300))
            prev_meta = {}
            if previous and isinstance(previous[0], dict) and isinstance(previous[0].get("eventMetadata"), dict):
                prev_meta = previous[0]["eventMetadata"]
            prev_final = _btc_price(prev_meta.get("finalPrice"))
            if prev_final is not None:
                beat = prev_final
                source = "gamma-previous-finalPrice"
        return {
            "priceToBeat": beat,
            "finalPrice": final,
            "source": source,
            "official": beat is not None,
            "retrieved_at": utc_iso(),
        }
    return cached("official:" + str(start), 1, load, stale_ttl=30)


def polymarket_event(slug: str) -> dict[str, Any]:
    if not re.fullmatch(r"btc-updown-5m-\d{9,11}", slug):
        raise ValueError("Slug de mercado no válido")

    def load():
        payload = gamma_events(slug)
        if not isinstance(payload, list) or not payload:
            return {"found": False, "slug": slug}
        event = payload[0]
        markets = event.get("markets") or []
        if not markets:
            return {"found": False, "slug": slug}
        market = markets[0]
        outcomes = parse_json_array(market.get("outcomes"))
        version = str(market.get("version", "")).lower()
        # La documentación V2 pide elegir por version aunque ambos campos vengan llenos.
        if version == "v2":
            id_field = "positionIds"
        elif version in ("", "v1"):
            id_field = "clobTokenIds" if parse_json_array(market.get("clobTokenIds")) else "positionIds"
        else:
            id_field = "positionIds" if parse_json_array(market.get("positionIds")) else "clobTokenIds"
        tokens = parse_json_array(market.get(id_field))
        token_map = {str(outcome).lower(): str(tokens[i]) for i, outcome in enumerate(outcomes) if i < len(tokens)}
        up_token, down_token = token_map.get("up"), token_map.get("down")
        up_quote: dict[str, Any] = {"bid": None, "ask": None}
        down_quote: dict[str, Any] = {"bid": None, "ask": None}
        book_errors = []
        if up_token:
            try: up_quote = clob_quote(up_token)
            except Exception as exc: book_errors.append("UP: " + type(exc).__name__)
        else:
            book_errors.append("Falta el identificador UP")
        if down_token:
            try: down_quote = clob_quote(down_token)
            except Exception as exc: book_errors.append("DOWN: " + type(exc).__name__)
        else:
            book_errors.append("Falta el identificador DOWN")
        url = "https://polymarket.com/event/" + str(event.get("slug") or slug)
        resolution_source = market.get("resolutionSource") or event.get("resolutionSource") or ""
        description = market.get("description") or event.get("description") or ""
        meta = event.get("eventMetadata") if isinstance(event.get("eventMetadata"), dict) else {}
        return {
            "found": True,
            "version": "v2" if id_field == "positionIds" else "v1",
            "slug": slug,
            "title": str(event.get("title") or market.get("question") or slug)[:300],
            "url": url,
            "upToken": up_token,
            "downToken": down_token,
            "up": up_quote,
            "down": down_quote,
            "priceToBeat": _as_float(meta.get("priceToBeat")),
            "finalPrice": _as_float(meta.get("finalPrice")),
            "liquidity": _as_float(market.get("liquidity") or event.get("liquidity")),
            "resolutionSource": str(resolution_source)[:500],
            "description": str(description)[:2000],
            "endDate": market.get("endDate") or event.get("endDate") or "",
            "acceptingOrders": None if market.get("acceptingOrders", None) is None else bool(market.get("acceptingOrders")),
            "bookError": "; ".join(book_errors) if book_errors else None,
            "tickSize": _as_float(market.get("orderPriceMinTickSize")),
            "closed": bool(market.get("closed")),
            "resolutionStatus": str(market.get("resolutionStatus") or "")[:40],
            "outcomePrices": parse_json_array(market.get("outcomePrices")),
            "fees": {
                "feesEnabled": market.get("feesEnabled") if isinstance(market.get("feesEnabled"), bool) else None,
                "feeType": str(market.get("feeType") or "")[:80],
                "takerBaseFee": _as_float(market.get("takerBaseFee")),
                "makerBaseFee": _as_float(market.get("makerBaseFee")),
                "feeSchedule": _fee_schedule(market.get("feeSchedule")),
            },
            "retrieved_at": utc_iso(),
        }
    return cached("polymarket:" + slug, 3, load, stale_ttl=20)


def _fee_schedule(value: Any) -> dict[str, Any] | None:
    raw = value
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, dict):
        return None
    taker_only = raw.get("takerOnly")
    return {
        "exponent": _as_float(raw.get("exponent")),
        "rate": _as_float(raw.get("rate")),
        "takerOnly": taker_only if isinstance(taker_only, bool) else None,
        "rebateRate": _as_float(raw.get("rebateRate")),
    }


def _as_float(value):
    try:
        result = float(value)
        return result if result == result else None
    except (TypeError, ValueError):
        return None


def _btc_price(value):
    price = _as_float(value)
    if price is None or price <= 0:
        return None
    return price


def norm_cdf(z: float) -> float:
    t = 1 / (1 + 0.2316419 * abs(z))
    d = 0.3989423 * pow(2.718281828459045, -z * z / 2)
    p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))))
    return 1 - p if z > 0 else p


def prob_up(price: float, strike: float, sigma1m: float, secs_left: float, avg_so_far: float | None = None, k: float = 0.94) -> float | None:
    if not all(isinstance(v, (int, float)) and v == v for v in (price, strike, sigma1m, secs_left)):
        return None
    if price <= 0 or strike <= 0 or sigma1m < 0 or secs_left < 0 or secs_left > 300:
        return None
    avg = price if avg_so_far is None else avg_so_far
    s = k * sigma1m / (60 ** 0.5)
    if secs_left >= 60:
        mean, sd = price, s * max(0.0, secs_left - 40) ** 0.5
    else:
        mean = (avg * (60 - secs_left) + price * secs_left) / 60
        sd = s * ((secs_left ** 3) / 10800) ** 0.5
    return norm_cdf((mean - strike) / max(sd, 1e-9))


def fee_cost(ask: float | None) -> float | None:
    if ask is None or ask < 0 or ask > 1:
        return None
    return ask + learn.HEADLINE_FEE


def refresh_twap_samples() -> None:
    with TWAP_LOCK:
        have = len(TWAP_SAMPLES) >= 30
    limit = 120 if have else 1000
    raw = http_json(f"https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1s&limit={limit}", timeout=8)
    samples = []
    if isinstance(raw, list):
        for row in raw:
            try:
                samples.append((int(row[0]) // 1000, float(row[4])))
            except (TypeError, ValueError, IndexError):
                continue
    if len(samples) < 30 and not have:
        raise RuntimeError("Muestra TWAP insuficiente")
    if not samples:
        raise RuntimeError("Muestra TWAP insuficiente")
    with TWAP_LOCK:
        if not TWAP_SAMPLES or not have:
            TWAP_SAMPLES[:] = samples
            return
        merged = {stamp: price for stamp, price in TWAP_SAMPLES}
        for stamp, price in samples:
            merged[stamp] = price
        ordered = sorted(merged.items())[-1200:]
        TWAP_SAMPLES[:] = ordered


def twap_at(ts: int, window: int = 60) -> float | None:
    with TWAP_LOCK:
        vals = [price for stamp, price in TWAP_SAMPLES if ts - window < stamp <= ts]
    if len(vals) < max(8, window // 6):
        return None
    return sum(vals) / len(vals)


def sigma_1m_from_samples() -> float | None:
    with TWAP_LOCK:
        samples = list(TWAP_SAMPLES)
    if len(samples) < 70:
        return None
    by_min: dict[int, float] = {}
    for stamp, price in samples:
        by_min[stamp // 60] = price
    closes = [by_min[k] for k in sorted(by_min)]
    if len(closes) < 8:
        return None
    diffs = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    mean = sum(diffs) / len(diffs)
    var = sum((d - mean) ** 2 for d in diffs) / (len(diffs) - 1)
    return var ** 0.5


def estimated_barrier(now: int | None = None) -> dict[str, Any]:
    with TWAP_LOCK:
        last = TWAP_SAMPLES[-1][0] if TWAP_SAMPLES else 0
    age = time.time() - last
    if last == 0 or age > 12:
        try:
            refresh_twap_samples()
        except Exception:
            pass
    elif age > 4:
        _refresh_twap_async()
    now = int(now or time.time())
    start = now - (now % 300)
    end = start + 300
    secs_left = max(0, end - now)
    strike = twap_at(start)
    twap_now = twap_at(now)
    with TWAP_LOCK:
        spot = TWAP_SAMPLES[-1][1] if TWAP_SAMPLES else None
        updated = TWAP_SAMPLES[-1][0] if TWAP_SAMPLES else None
        closing = [price for stamp, price in TWAP_SAMPLES if end - 60 < stamp <= now] if secs_left < 60 else []
    avg_so_far = (sum(closing) / len(closing)) if closing else spot
    sigma = sigma_1m_from_samples()
    price_for_model = twap_now if twap_now is not None else spot
    p_up = None
    if price_for_model and strike and sigma is not None:
        p_up = prob_up(price_for_model, strike, sigma, secs_left, avg_so_far)
    return {
        "official": False,
        "source": "binance-1s-estimated",
        "label": "TWAP 60s estimado con velas de 1s de Binance. No es el TWAP Chainlink de resolución.",
        "windowStart": start,
        "secondsLeft": secs_left,
        "strike": strike,
        "strikeReady": strike is not None,
        "twapNow": twap_now,
        "spot": spot,
        "avgSoFar": avg_so_far,
        "sigma1m": sigma,
        "pUp": p_up,
        "distance": (price_for_model - strike) if price_for_model is not None and strike is not None else None,
        "sampleAt": updated,
        "retrieved_at": utc_iso(),
    }


def _refresh_twap_async() -> None:
    global TWAP_REFRESHING
    with TWAP_REFRESH_LOCK:
        if TWAP_REFRESHING:
            return
        TWAP_REFRESHING = True
    def worker():
        global TWAP_REFRESHING
        try:
            refresh_twap_samples()
        except Exception:
            pass
        finally:
            with TWAP_REFRESH_LOCK:
                TWAP_REFRESHING = False
    threading.Thread(target=worker, name="twap-refresh", daemon=True).start()


def barrier_snapshot(now: int | None = None) -> dict[str, Any]:
    if now is None:
        start = int(time.time())
        start -= start % 300
        return cached("barrier:live:" + str(start), 1, lambda: _barrier_snapshot(None), stale_ttl=4)
    return _barrier_snapshot(now)


def _barrier_snapshot(now: int | None = None) -> dict[str, Any]:
    stamp = int(now or time.time())
    start = stamp - (stamp % 300)
    official_box: dict[str, Any] = {}
    def load_official():
        try:
            official_box["value"] = official_window(start)
        except Exception:
            official_box["value"] = {"priceToBeat": None, "finalPrice": None, "source": None, "official": False}
    worker = threading.Thread(target=load_official, name="gamma-official", daemon=True)
    worker.start()
    estimated = estimated_barrier(stamp)
    worker.join(timeout=8)
    official = official_box.get("value") or {"priceToBeat": None, "finalPrice": None, "source": None, "official": False}
    live = {"price": None, "openPrice": None, "timestamp": None, "source": None, "stale": False}
    try:
        live = polymarket_live_twap(start)
    except Exception:
        live = {"price": None, "openPrice": None, "timestamp": None, "source": None, "stale": False}
    gamma_beat = official.get("priceToBeat") if official.get("official") else None
    page_beat = gamma_beat if gamma_beat is not None else live.get("openPrice")
    strike = page_beat if page_beat is not None else estimated.get("strike")
    price = live.get("price")
    sigma = estimated.get("sigma1m")
    secs_left = estimated.get("secondsLeft")
    p_up = None
    if price and strike and sigma is not None and secs_left is not None:
        p_up = prob_up(price, strike, sigma, secs_left, price)
    official_ok = bool(gamma_beat is not None)
    beat_match = decide.prices_match(page_beat, gamma_beat) if gamma_beat is not None else decide.prices_match(page_beat, live.get("openPrice"))
    live_match = price is not None
    return {
        **estimated,
        "official": official_ok,
        "officialStrike": official_ok,
        "currentPriceOfficial": price is not None,
        "source": official.get("source") if official_ok else ("polymarket-openPrice" if page_beat is not None else "binance-1s-estimated"),
        "label": (
            "Price to beat oficial de Gamma. Precio actual: último TWAP Chainlink de 60 s que Polymarket publica en su historial público."
            if official_ok and price is not None else
            "Falta el price to beat de Gamma o el TWAP público de Polymarket. No se sustituye por Binance."
        ),
        "strike": strike,
        "strikeReady": strike is not None,
        "estimatedStrike": estimated.get("strike"),
        "priceToBeat": gamma_beat if gamma_beat is not None else page_beat,
        "gammaPriceToBeat": gamma_beat,
        "pageOpenPrice": live.get("openPrice"),
        "finalPrice": official.get("finalPrice"),
        "spot": price,
        "twapNow": price,
        "livePrice": price,
        "livePriceAt": live.get("timestamp"),
        "liveStale": bool(live.get("stale")),
        "binanceEstimate": estimated.get("twapNow") if estimated.get("twapNow") is not None else estimated.get("spot"),
        "pUp": p_up,
        "distance": (price - strike) if price is not None and strike is not None else None,
        "liveChainlink": price is not None,
        "priceCheck": {
            "priceToBeatShown": decide.page_price(strike if official_ok or page_beat is not None else None),
            "priceToBeatPoly": decide.page_price(gamma_beat if gamma_beat is not None else live.get("openPrice")),
            "priceToBeatMatch": bool(beat_match and page_beat is not None),
            "liveShown": decide.page_price(price),
            "livePoly": decide.page_price(live.get("price")),
            "liveMatch": decide.prices_match(price, live.get("price")),
            "note": (
                "Price to beat coincide con Gamma. El precio actual es el último TWAP del historial público que Polymarket carga para Current Price, con los mismos dos decimales."
                if beat_match and live_match else
                "La comprobación con Polymarket todavía no cierra: falta Gamma o el historial TWAP público."
            ),
        },
        "liveChainlinkNote": (
            "El socket antiguo wss://ws-live-data.polymarket.com ya no entrega precios. "
            "El tick PolyBolt pide credenciales CLOB y una clave Chainlink. "
            "El precio en vivo de esta mesa es el último punto del historial TWAP público de Polymarket, la misma serie que la página carga para el precio actual."
        ),
    }


def geoblock_status() -> dict[str, Any]:
    def load():
        data = http_json("https://polymarket.com/api/geoblock", timeout=8)
        if not isinstance(data, dict):
            raise ValueError("Geoblock no válido")
        return {
            "blocked": bool(data.get("blocked")),
            "country": str(data.get("country") or "")[:8],
            "region": str(data.get("region") or "")[:16],
            "scope": "server",
            "note": "Comprobado desde la IP del servidor, no desde la del visitante.",
            "retrieved_at": utc_iso(),
        }
    return cached("geoblock", 300, load, stale_ttl=900)


def _outcome_from_market(market: dict[str, Any]) -> str | None:
    prices = parse_json_array(market.get("outcomePrices"))
    outcomes = parse_json_array(market.get("outcomes"))
    if len(prices) < 2 or len(outcomes) < 2:
        return None
    try:
        nums = [float(x) for x in prices]
    except (TypeError, ValueError):
        return None
    if max(nums) < 0.95:
        return None
    winner = str(outcomes[nums.index(max(nums))]).upper()
    if winner in ("UP", "DOWN"):
        return winner
    return None


def resolve_window(start: int) -> None:
    official = official_window(start)
    outcome = None
    source = None
    final = official.get("finalPrice")
    beat = official.get("priceToBeat")
    if final is not None and beat is not None:
        outcome = "UP" if final >= beat else "DOWN"
        source = "gamma-eventMetadata"
    else:
        payload = gamma_events("btc-updown-5m-" + str(start))
        if payload:
            markets = payload[0].get("markets") or []
            if markets:
                outcome = _outcome_from_market(markets[0])
                source = "gamma-outcomePrices" if outcome else None
    if outcome:
        with database() as con:
            con.execute(
                """UPDATE window_log
                   SET outcome=?, resolved_at=?, resolution_source=?, final_price=?, price_to_beat=COALESCE(price_to_beat, ?)
                   WHERE window_start=? AND outcome IS NULL""",
                (outcome, utc_iso(), source, final, beat, start),
            )
            if final is not None:
                con.execute(
                    """UPDATE window_log SET final_price=?, resolution_source=?, outcome=?
                       WHERE window_start=? AND final_price IS NULL""",
                    (final, "gamma-eventMetadata", outcome, start),
                )
            con.execute(
                "UPDATE shadow_log SET outcome=? WHERE window_start=? AND outcome IS NULL",
                (outcome, start),
            )
    fill_missing_window_prices(start, final, beat)


def _positive_price(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def fill_missing_window_prices(start: int, final: float | None = None, beat: float | None = None) -> None:
    with database() as con:
        row = con.execute(
            """SELECT price_to_beat, live_price, spot, strike, final_price, decision_elapsed
               FROM window_log WHERE window_start=?""",
            (start,),
        ).fetchone()
        if not row:
            return
        price_to_beat = _positive_price(row["price_to_beat"]) or _positive_price(beat) or _positive_price(row["strike"])
        live = _positive_price(row["live_price"]) or _positive_price(row["spot"])
        if live is None:
            tick = None
            if row["decision_elapsed"] is not None:
                tick = con.execute(
                    """SELECT live_price, price_to_beat FROM window_tick
                       WHERE window_start=? AND live_price IS NOT NULL
                       ORDER BY ABS(elapsed - ?) LIMIT 1""",
                    (start, float(row["decision_elapsed"])),
                ).fetchone()
            if tick is None:
                tick = con.execute(
                    """SELECT live_price, price_to_beat FROM window_tick
                       WHERE window_start=? AND live_price IS NOT NULL
                       ORDER BY elapsed DESC LIMIT 1""",
                    (start,),
                ).fetchone()
            if tick:
                live = _positive_price(tick["live_price"])
                price_to_beat = price_to_beat or _positive_price(tick["price_to_beat"])
        final_price = _positive_price(row["final_price"]) or _positive_price(final)
        con.execute(
            """UPDATE window_log SET
                 price_to_beat=COALESCE(price_to_beat, ?),
                 live_price=COALESCE(live_price, ?),
                 spot=COALESCE(spot, ?),
                 final_price=COALESCE(final_price, ?)
               WHERE window_start=?""",
            (price_to_beat, live, live, final_price, start),
        )


def _shadow_from_forecast(p_learned: float | None, ask_up: float | None, ask_down: float | None, seen: int) -> str:
    side = learn.side_if_edge(p_learned, ask_up, ask_down, seen)
    return side if side in ("UP", "DOWN") else "ABSTENERSE"


def _backfill_shadow(con: sqlite3.Connection) -> None:
    """Fill shadow sides for windows recorded before v1.09. Does not change decisions."""
    rows = con.execute(
        """SELECT w.window_start, w.decision, w.ask_up, w.ask_down, w.shadow_side, w.outcome, f.p_learned
           FROM window_log w LEFT JOIN model_forecast f ON f.window_start=w.window_start
           ORDER BY w.window_start ASC"""
    ).fetchall()
    seen = 0
    for row in rows:
        if row["shadow_side"] not in ("UP", "DOWN", "ABSTENERSE"):
            p = row["p_learned"]
            shadow = _shadow_from_forecast(None if p is None else float(p), row["ask_up"], row["ask_down"], seen)
            con.execute("UPDATE window_log SET shadow_side=? WHERE window_start=?", (shadow, row["window_start"]))
        if row["outcome"] in ("UP", "DOWN") and row["p_learned"] is not None:
            seen += 1
    ticks = con.execute(
        """SELECT window_start, elapsed, p_up, ask_up, ask_down, shadow_side
           FROM window_tick WHERE shadow_side IS NULL OR shadow_side NOT IN ('UP','DOWN','ABSTENERSE')"""
    ).fetchall()
    for tick in ticks:
        shadow = _shadow_from_forecast(tick["p_up"], tick["ask_up"], tick["ask_down"], 0)
        con.execute(
            "UPDATE window_tick SET shadow_side=? WHERE window_start=? AND elapsed=?",
            (shadow, tick["window_start"], tick["elapsed"]),
        )


def current_commit_second() -> int:
    with database() as con:
        row = con.execute("SELECT commit_second FROM timing_state WHERE id=1").fetchone()
    return decide.commit_second(None if not row else row[0])


def pretrained_meta() -> dict[str, Any]:
    path = ROOT / "model" / "pretrained.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def seed_pretrained(con: sqlite3.Connection) -> None:
    """Load the shipped walk-forward weights when this database has learned less."""
    path = ROOT / "model" / "pretrained.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    weights = payload.get("weights")
    learned = payload.get("windowsLearned")
    if not isinstance(weights, list) or len(weights) != learn.FEATURE_COUNT:
        return
    expected = payload.get("sha256")
    sidecar_path = ROOT / "model" / "pretrained.sha256"
    try:
        sidecar = sidecar_path.read_text(encoding="utf-8").strip()
    except OSError:
        sidecar = ""
    if expected:
        body = {key: payload[key] for key in payload if key != "sha256"}
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        if digest != expected or sidecar != expected:
            print("modelo preentrenado: el hash SHA-256 no coincide; no se carga", flush=True)
            return
    elif sidecar:
        print("modelo preentrenado: falta el hash dentro del JSON; no se carga", flush=True)
        return
    try:
        learned_n = int(learned)
    except (TypeError, ValueError):
        return
    row = con.execute("SELECT windows_learned FROM model_state WHERE id=1").fetchone()
    if row and int(row["windows_learned"]) >= learned_n:
        return
    con.execute(
        """INSERT INTO model_state(id, weights, windows_learned, updated_at) VALUES (1,?,?,?)
           ON CONFLICT(id) DO UPDATE SET weights=excluded.weights, windows_learned=excluded.windows_learned, updated_at=excluded.updated_at""",
        (learn.dumps([float(x) for x in weights]), learned_n, learn.utc_now()),
    )
    timing = con.execute("SELECT samples FROM timing_state WHERE id=1").fetchone()
    commit = payload.get("commitSecond")
    if timing is None and commit is not None:
        con.execute(
            """INSERT INTO timing_state(id, commit_second, samples, reason, updated_at) VALUES (1,?,?,?,?)""",
            (decide.commit_second(commit), 0, "Segundo elegido en el backlearning histórico por P&L tras comisión.", learn.utc_now()),
        )


def claim_collector_lease() -> bool:
    """Only one process records a window at a time. The holder renews the lease."""
    now = time.time()
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT owner, heartbeat_at FROM collector_lease WHERE id=1").fetchone()
        if row and row["owner"] and row["owner"] != COLLECTOR_OWNER and (now - float(row["heartbeat_at"])) < COLLECTOR_LEASE_S:
            con.commit()
            return False
        con.execute(
            """INSERT INTO collector_lease(id, owner, heartbeat_at) VALUES (1, ?, ?)
               ON CONFLICT(id) DO UPDATE SET owner=excluded.owner, heartbeat_at=excluded.heartbeat_at""",
            (COLLECTOR_OWNER, now),
        )
        con.commit()
        return True
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def write_paper_csv() -> None:
    path = DATA_DIR / "5tc-paper.csv"
    path.write_text(paper_csv(), encoding="utf-8")


def record_paper_window() -> None:
    if not claim_collector_lease():
        return
    barrier = barrier_snapshot()
    start = int(barrier["windowStart"])
    now = int(time.time())
    elapsed = max(0, now - start)
    try:
        market = polymarket_event("btc-updown-5m-" + str(start))
    except Exception:
        market = {"found": False}
    ask_up = _as_float((market.get("up") or {}).get("ask")) if isinstance(market, dict) else None
    ask_down = _as_float((market.get("down") or {}).get("ask")) if isinstance(market, dict) else None
    bid_up = _as_float((market.get("up") or {}).get("bid")) if isinstance(market, dict) else None
    bid_down = _as_float((market.get("down") or {}).get("bid")) if isinstance(market, dict) else None
    spread_up = (ask_up - bid_up) if ask_up is not None and bid_up is not None else None
    book = {
        "ask_up": ask_up, "ask_down": ask_down, "bid_up": bid_up, "bid_down": bid_down,
        "price_to_beat": barrier.get("priceToBeat"), "spot": barrier.get("livePrice"),
        "p_up": barrier.get("pUp"), "window_start": start, "recorded_at": utc_iso(),
    }
    p_market = learn.market_prob(book)
    p_early_market = learn.early_market_prob(book)
    with database() as con:
        state = con.execute("SELECT weights, windows_learned, low_conviction_blend FROM model_state WHERE id=1").fetchone()
        weights = learn.loads(None if not state else state["weights"])
        seen = 0 if not state else int(state["windows_learned"])
        blend = bool(state and state["low_conviction_blend"])
    feats = learn.features(book)
    p_learned = learn.predict(weights, feats, p_market, seen)
    if blend:
        p_learned = learn.blend_low_conviction(p_learned, p_market, learn.low_conviction(book))
    shadow_now = _shadow_from_forecast(p_learned, ask_up, ask_down, seen)
    picked_side, picked_confidence = decide.public_model_decision(
        p_learned, p_market, barrier.get("pUp"), barrier.get("livePrice"), barrier.get("priceToBeat")
    )
    side_now = picked_side if elapsed >= decide.DEADLINE_S and picked_side else "WAIT"
    chosen = current_commit_second()
    with PAPER_LOCK:
        with database() as con:
            row = con.execute("SELECT locked, decision FROM window_log WHERE window_start=?", (start,)).fetchone()
            already_locked = bool(row and row["locked"] and row["decision"] in ("UP", "DOWN"))
            if elapsed < decide.WINDOW_S and barrier.get("livePrice") is not None:
                con.execute(
                    """INSERT OR REPLACE INTO window_tick(
                        window_start, elapsed, captured_at, live_price, price_to_beat, p_up, p_market, ask_up, ask_down, side, shadow_side
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (start, float(elapsed), utc_iso(), barrier.get("livePrice"), barrier.get("priceToBeat"), p_learned, p_market, ask_up, ask_down, side_now, shadow_now),
                )
            lock_side, lock_confidence, early_lock = decide.next_lock(
                elapsed, already_locked, barrier.get("pUp"), barrier.get("livePrice"), barrier.get("priceToBeat"),
                barrier.get("sigma1m"), p_early_market, picked_side, picked_confidence,
            )
            remember_lock_snap(start, barrier, p_early_market, picked_side, picked_confidence)
            if lock_side:
                side = lock_side
                confidence = lock_confidence
                shadow = shadow_now
                if row:
                    con.execute(
                        """UPDATE window_log SET locked=1, decision=?, candidate=?, decision_elapsed=?, confidence=?,
                           live_price=?, features=?, shadow_side=?, p_up=?, ask_up=?, ask_down=?, spot=?,
                           price_to_beat=COALESCE(price_to_beat, ?), early_lock=?
                           WHERE window_start=? AND (locked=0 OR decision NOT IN ('UP','DOWN'))""",
                        (side, side, float(elapsed), confidence, barrier.get("livePrice"), learn.dumps(feats), shadow, p_learned, ask_up, ask_down, barrier.get("livePrice"), barrier.get("priceToBeat"), 1 if early_lock else 0, start),
                    )
                else:
                    con.execute(
                        """INSERT OR IGNORE INTO window_log(
                            window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down,
                            candidate, decision, bid_up, bid_down, price_to_beat, spread_up,
                            locked, decision_elapsed, confidence, live_price, features, shadow_side, early_lock
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,?)""",
                        (
                            start, utc_iso(), barrier.get("strike"), barrier.get("source") or "polymarket",
                            barrier.get("livePrice"), p_learned, ask_up, ask_down, side, side,
                            bid_up, bid_down, barrier.get("priceToBeat"), spread_up,
                            float(elapsed), confidence, barrier.get("livePrice"), learn.dumps(feats),
                            shadow, 1 if early_lock else 0,
                        ),
                    )
            pending = con.execute(
                """SELECT window_start FROM window_log
                   WHERE window_start < ? AND (
                     outcome IS NULL OR final_price IS NULL OR price_to_beat IS NULL
                     OR (decision IN ('UP','DOWN') AND live_price IS NULL)
                   ) ORDER BY window_start DESC LIMIT 12""",
                (start,),
            ).fetchall()
            stale = con.execute(
                "SELECT window_start FROM window_log WHERE locked=0 AND window_start < ?",
                (start,),
            ).fetchall()
    for old in stale:
        with database() as con:
            con.execute(
                """UPDATE window_log SET locked=1,
                   decision_elapsed=COALESCE(decision_elapsed, 180)
                   WHERE window_start=? AND locked=0""",
                (int(old[0]),),
            )
    for row in pending:
        try:
            resolve_window(int(row[0]))
        except Exception:
            continue
    try:
        sync_learner()
    except Exception:
        pass
    if elapsed >= decide.DEADLINE_S and elapsed < decide.WINDOW_S:
        try:
            record_internal_book(start, elapsed, market if isinstance(market, dict) else {})
        except Exception:
            pass
        try:
            record_shadow(start, elapsed, barrier, ask_up, ask_down)
        except Exception:
            pass


def _levels(raw: Any) -> list[list[float]]:
    out = []
    if not isinstance(raw, list):
        return out
    for level in raw:
        if not isinstance(level, dict):
            continue
        price = _as_float(level.get("price"))
        size = _as_float(level.get("size", level.get("quantity")))
        if price is None or price <= 0:
            continue
        out.append([price, 0.0 if size is None or size < 0 else size])
    return out


def record_internal_book(start: int, elapsed: float, market: dict[str, Any]) -> None:
    """Full book, both sides, once per second from 180 s. Internal only."""
    books = {}
    for side, token in (("up", market.get("upToken")), ("down", market.get("downToken"))):
        if not token:
            books[side] = {"bids": [], "asks": []}
            continue
        data = http_json("https://clob.polymarket.com/book?" + urllib.parse.urlencode({"token_id": token}), timeout=6)
        books[side] = {
            "bids": _levels(data.get("bids") if isinstance(data, dict) else None),
            "asks": _levels(data.get("asks") if isinstance(data, dict) else None),
        }
    with database() as con:
        con.execute(
            """INSERT OR REPLACE INTO book_snap(window_start, elapsed, captured_at, up_bids, up_asks, down_bids, down_asks)
               VALUES (?,?,?,?,?,?,?)""",
            (
                start, float(int(elapsed)), utc_iso(),
                json.dumps(books["up"]["bids"]), json.dumps(books["up"]["asks"]),
                json.dumps(books["down"]["bids"]), json.dumps(books["down"]["asks"]),
            ),
        )
        locked = con.execute(
            "SELECT decision_elapsed, ask_up, ask_down FROM window_log WHERE window_start=? AND locked=1",
            (start,),
        ).fetchone()
        if locked and locked["decision_elapsed"] is not None and elapsed >= float(locked["decision_elapsed"]) + 2:
            existing = con.execute("SELECT latency_ask_up FROM shadow_log WHERE window_start=?", (start,)).fetchone()
            if existing is None or existing["latency_ask_up"] is None:
                up_asks = books["up"]["asks"]
                down_asks = books["down"]["asks"]
                lat_up = min((row[0] for row in up_asks), default=None)
                lat_down = min((row[0] for row in down_asks), default=None)
                con.execute(
                    """INSERT INTO shadow_log(window_start, captured_at, latency_ask_up, latency_ask_down)
                       VALUES (?,?,?,?)
                       ON CONFLICT(window_start) DO UPDATE SET latency_ask_up=excluded.latency_ask_up, latency_ask_down=excluded.latency_ask_down""",
                    (start, utc_iso(), lat_up, lat_down),
                )


def _horizon_prob(slug: str) -> float | None:
    try:
        payload = gamma_events(slug)
    except Exception:
        return None
    if not payload:
        return None
    market = (payload[0].get("markets") or [None])[0]
    if not isinstance(market, dict):
        return None
    prices = parse_json_array(market.get("outcomePrices"))
    outcomes = parse_json_array(market.get("outcomes"))
    for outcome, price in zip(outcomes, prices):
        if str(outcome).lower() == "up":
            return _as_float(price)
    return _as_float(prices[0]) if prices else None


def _shadow_history() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with database() as con:
        rows = con.execute(
            """SELECT COALESCE(s.outcome, w.outcome) AS outcome, s.p_twap, s.twap_side, s.cross_side, w.ask_up, w.ask_down, w.p_up
               FROM shadow_log s JOIN window_log w ON w.window_start=s.window_start
               WHERE COALESCE(s.outcome, w.outcome) IN ('UP','DOWN')
               ORDER BY s.window_start ASC"""
        ).fetchall()
    twap_rows = []
    cross_rows = []
    for row in rows:
        market = None
        if row["ask_up"] is not None and row["ask_down"] is not None and (row["ask_up"] + row["ask_down"]) > 0:
            market = float(row["ask_up"]) / (float(row["ask_up"]) + float(row["ask_down"]))
        base = {
            "outcome": row["outcome"],
            "p_market": market,
            "ask_up": row["ask_up"],
            "ask_down": row["ask_down"],
        }
        twap_rows.append({**base, "p_twap": row["p_twap"], "twap_side": row["twap_side"]})
        # The cross idea has a side, not its own probability. Score it against the market price.
        cross_rows.append({**base, "p_cross": market, "cross_side": row["cross_side"]})
    return twap_rows, cross_rows


def _idea_side(barrier: dict[str, Any], ask_up: float | None, ask_down: float | None, p_market: float | None) -> str:
    secs_left = max(0, decide.WINDOW_S - max(0, int(time.time()) - int(barrier["windowStart"])))
    p_twap = shadow.twap_final_probability(
        barrier.get("livePrice"), barrier.get("priceToBeat"), barrier.get("sigma1m"), secs_left,
        barrier.get("avgSoFar"), 1 if barrier.get("avgSoFar") else 0,
    )
    twap_side = None
    if p_twap is not None and ask_up is not None and ask_down is not None:
        twap_side = learn.side_if_edge(p_twap, ask_up, ask_down, 0) or "WAIT"
    now = int(time.time())
    p15 = _horizon_prob("btc-updown-15m-" + str(now - (now % 900)))
    p1h = _horizon_prob("btc-updown-1h-" + str(now - (now % 3600)))
    p5 = p_market
    if p5 is None and ask_up is not None and ask_down is not None and (ask_up + ask_down) > 0:
        p5 = ask_up / (ask_up + ask_down)
    cross = shadow.cross_horizon(p5, p15, p1h)
    twap_rows, cross_rows = _shadow_history()
    return shadow.promoted_side(False, "WAIT", twap_rows, cross_rows, twap_side, cross.get("side"))


def record_shadow(start: int, elapsed: float, barrier: dict[str, Any], ask_up: float | None, ask_down: float | None) -> None:
    secs_left = max(0, decide.WINDOW_S - elapsed)
    price = barrier.get("livePrice")
    strike = barrier.get("priceToBeat")
    sigma = barrier.get("sigma1m")
    p_twap = shadow.twap_final_probability(price, strike, sigma, secs_left, barrier.get("avgSoFar"), 1 if barrier.get("avgSoFar") else 0)
    now = int(time.time())
    p15 = _horizon_prob("btc-updown-15m-" + str(now - (now % 900)))
    p1h = _horizon_prob("btc-updown-1h-" + str(now - (now % 3600)))
    p5 = None
    if ask_up is not None and ask_down is not None and (ask_up + ask_down) > 0:
        p5 = ask_up / (ask_up + ask_down)
    elif ask_up is not None:
        p5 = ask_up
    elif ask_down is not None:
        p5 = 1 - ask_down
    cross = shadow.cross_horizon(p5, p15, p1h)
    twap_side = None
    if p_twap is not None and ask_up is not None and ask_down is not None:
        twap_side = learn.side_if_edge(p_twap, ask_up, ask_down, 0) or "WAIT"
    with database() as con:
        con.execute(
            """INSERT INTO shadow_log(window_start, captured_at, p_twap, twap_side, cross_note, cross_side)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(window_start) DO UPDATE SET
                 captured_at=excluded.captured_at,
                 p_twap=COALESCE(shadow_log.p_twap, excluded.p_twap),
                 twap_side=COALESCE(shadow_log.twap_side, excluded.twap_side),
                 cross_note=excluded.cross_note,
                 cross_side=excluded.cross_side""",
            (start, utc_iso(), p_twap, twap_side, cross.get("note"), cross.get("side")),
        )


def _bucket_label(p_up: float) -> str:
    edge = min(9, max(0, int(p_up * 10)))
    return f"{edge * 10}-{edge * 10 + 10}%"


WINDOWS_BASE = 8589
TRAINED_THROUGH = 1798819200


def windows_since_base() -> int:
    """Closed windows saved locally after the 8,589-window training base."""
    meta = pretrained_meta()
    through = int(meta.get("trainedThrough") or TRAINED_THROUGH)
    with database() as con:
        row = con.execute(
            """SELECT COUNT(*) FROM window_log
               WHERE COALESCE(missed, 0)=0
                 AND window_start > ?
                 AND outcome IN ('UP', 'DOWN')""",
            (through,),
        ).fetchone()
    return int(row[0] if row else 0)


def windows_total() -> int:
    meta = pretrained_meta()
    base = int(meta.get("windowsUsed") or meta.get("windowsLearned") or WINDOWS_BASE)
    return base + windows_since_base()


def paper_rows() -> list[sqlite3.Row]:
    with database() as con:
        return con.execute(
            """SELECT window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down, bid_up, bid_down,
                      spread_up, candidate, decision, outcome, resolved_at, resolution_source, price_to_beat, final_price,
                      locked, decision_elapsed, confidence, live_price, shadow_side, early_lock
               FROM window_log WHERE COALESCE(missed, 0)=0 ORDER BY window_start DESC"""
        ).fetchall()


def paper_summary() -> dict[str, Any]:
    rows = paper_rows()
    resolved = [row for row in rows if row["outcome"]]
    hits = 0
    brier_sum = 0.0
    n = 0
    brier_n = 0
    paper_pnl = 0.0
    bets = 0
    spread_paid = 0.0
    early_hits = 0
    early_n = 0
    minute_hits = 0
    minute_n = 0
    buckets: dict[str, dict[str, float]] = {}
    for row in resolved:
        outcome_up = 1.0 if row["outcome"] == "UP" else 0.0
        if row["decision"] in ("UP", "DOWN") and row["outcome"] in ("UP", "DOWN"):
            n += 1
            if row["decision"] == row["outcome"]:
                hits += 1
            early = row["decision_elapsed"] is not None and float(row["decision_elapsed"]) < decide.DEADLINE_S
            if early:
                early_n += 1
                early_hits += int(row["decision"] == row["outcome"])
            else:
                minute_n += 1
                minute_hits += int(row["decision"] == row["outcome"])
        if row["p_up"] is not None:
            p_up = float(row["p_up"])
            brier_sum += (p_up - outcome_up) ** 2
            brier_n += 1
            label = _bucket_label(p_up)
            bucket = buckets.setdefault(label, {"n": 0, "predicted": 0.0, "up": 0.0})
            bucket["n"] += 1
            bucket["predicted"] += p_up
            bucket["up"] += outcome_up
        if row["decision"] in ("UP", "DOWN"):
            ask = row["ask_up"] if row["decision"] == "UP" else row["ask_down"]
            bid = row["bid_up"] if row["decision"] == "UP" else row["bid_down"]
            cost = fee_cost(ask) if ask is not None else None
            if cost:
                bets += 1
                paper_pnl += (1.0 - cost) if row["decision"] == row["outcome"] else -cost
                if bid is not None and ask is not None:
                    spread_paid += max(0.0, ask - bid)
    calibration = []
    for label in [f"{i * 10}-{i * 10 + 10}%" for i in range(10)]:
        bucket = buckets.get(label)
        if not bucket:
            calibration.append({"bucket": label, "n": 0, "meanPredicted": None, "observedUp": None})
            continue
        calibration.append({
            "bucket": label,
            "n": int(bucket["n"]),
            "meanPredicted": bucket["predicted"] / bucket["n"],
            "observedUp": bucket["up"] / bucket["n"],
        })
    target = 2000
    payload = {
        "windows": [dict(r) for r in rows[:40]],
        "resolved": len(resolved),
        "recorded": len(rows),
        "windowsBase": int(pretrained_meta().get("windowsUsed") or WINDOWS_BASE),
        "windowsSince": windows_since_base(),
        "windowsTotal": windows_total(),
        "targetWindows": target,
        "remainingToTarget": max(0, target - len(resolved)),
        "directionHits": hits,
        "directionN": n,
        "hitRate": (hits / n) if n else None,
        "earlyHits": early_hits,
        "earlyN": early_n,
        "minuteHits": minute_hits,
        "minuteN": minute_n,
        "brier": (brier_sum / brier_n) if brier_n else None,
        "paperBets": bets,
        "paperPnlPerShare": paper_pnl if bets else None,
        "spreadPaidPerShare": (spread_paid / bets) if bets else None,
        "calibration": calibration,
        "calibrated": False,
        "csv": "/api/paper.csv",
        "note": "Una decisión bloqueada por ventana. Si el lado es muy claro, puede bloquearse antes de 3:00; si no, se bloquea a los 3:00. El P&L usa solo esa decisión y el ask de ese momento, más la comisión de $0.01. No autoriza dinero real.",
        "lastCronAt": None,
        "cronRuns": 0,
        "model": model_summary(),
        "board": decision_board(),
    }
    with database() as con:
        cron = con.execute("SELECT last_run_at, runs FROM paper_cron WHERE id=1").fetchone()
    if cron:
        payload["lastCronAt"] = cron["last_run_at"]
        payload["cronRuns"] = int(cron["runs"])
    return payload


def paper_csv() -> str:
    rows = paper_rows()
    header = [
        "window_start", "recorded_at", "strike", "strike_source", "price_to_beat", "final_price", "spot", "p_up",
        "bid_up", "ask_up", "bid_down", "ask_down", "spread_up", "candidate", "decision", "outcome",
        "resolution_source", "resolved_at", "locked", "decision_elapsed", "confidence", "live_price", "shadow_side", "early_lock",
    ]
    lines = [",".join(header)]
    for row in reversed(rows):
        values = []
        for key in header:
            value = row[key] if key in row.keys() else ""
            text = "" if value is None else str(value)
            if any(ch in text for ch in ",\"\n"):
                text = '"' + text.replace('"', '""') + '"'
            values.append(text)
        lines.append(",".join(values))
    return "\n".join(lines) + "\n"


def mark_paper_cron(window_start: int | None) -> None:
    with database() as con:
        row = con.execute("SELECT runs FROM paper_cron WHERE id=1").fetchone()
        if row:
            con.execute(
                "UPDATE paper_cron SET last_run_at=?, last_window=?, runs=? WHERE id=1",
                (utc_iso(), window_start, int(row["runs"]) + 1),
            )
        else:
            con.execute(
                "INSERT INTO paper_cron(id, last_run_at, last_window, runs) VALUES (1,?,?,1)",
                (utc_iso(), window_start),
            )


def paper_stats() -> dict[str, Any]:
    summary = paper_summary()
    rows = paper_rows()
    resolved = [row for row in rows if row["outcome"]]
    first = resolved[-1]["window_start"] if resolved else None
    last = resolved[0]["window_start"] if resolved else None
    with database() as con:
        cron = con.execute("SELECT last_run_at, last_window, runs FROM paper_cron WHERE id=1").fetchone()
    return {
        "resolved": summary["resolved"],
        "recorded": summary["recorded"],
        "hitRate": summary["hitRate"],
        "directionHits": summary["directionHits"],
        "directionN": summary["directionN"],
        "earlyHits": summary["earlyHits"],
        "earlyN": summary["earlyN"],
        "minuteHits": summary["minuteHits"],
        "minuteN": summary["minuteN"],
        "brier": summary["brier"],
        "calibration": summary["calibration"],
        "paperPnlPerShare": summary["paperPnlPerShare"],
        "paperBets": summary["paperBets"],
        "firstWindow": first,
        "lastWindow": last,
        "firstWindowAt": utc_iso(first) if first else None,
        "lastWindowAt": utc_iso(last) if last else None,
        "targetWindows": summary["targetWindows"],
        "readyToJudge": summary["resolved"] >= summary["targetWindows"],
        "lastCronAt": cron["last_run_at"] if cron else None,
        "cronRuns": int(cron["runs"]) if cron else 0,
    }


def cron_secret_ok(provided: str) -> bool:
    expected = os.environ.get("CRON_SECRET", "").strip()
    if not expected or not provided:
        return False
    return hmac.compare_digest(
        hashlib.sha256(provided.encode("utf-8")).digest(),
        hashlib.sha256(expected.encode("utf-8")).digest(),
    )


def stats_token_ok(provided: str) -> bool:
    expected = PAPER_STATS_TOKEN
    if not expected or not provided:
        return False
    return hmac.compare_digest(
        hashlib.sha256(provided.encode("utf-8")).digest(),
        hashlib.sha256(expected.encode("utf-8")).digest(),
    )


MILESTONES = (500, 1000, 2000)
MILESTONE_SKIP_LOGGED = False


def milestone_webhook_url() -> str:
    raw = os.environ.get("MILESTONE_WEBHOOK_URL", "").strip()
    if not raw:
        return ""
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return raw


def milestone_backoff_seconds(attempts: int) -> int:
    return min(3600, 60 * (2 ** max(0, attempts)))


def milestone_payload(stats: dict[str, Any], milestone: int) -> dict[str, Any]:
    return {
        "milestone": milestone,
        "resolved": stats["resolved"],
        "hit_rate": stats["hitRate"],
        "brier": stats["brier"],
        "calibration": stats["calibration"],
        "pnl_after_fees": stats["paperPnlPerShare"],
        "first_window": stats["firstWindowAt"],
        "last_window": stats["lastWindowAt"],
        "app": "btc-five-desk",
    }


def notify_milestones() -> None:
    global MILESTONE_SKIP_LOGGED
    secret = os.environ.get("MILESTONE_WEBHOOK_SECRET", "").strip()
    raw_url = milestone_webhook_url()
    if not secret or not raw_url:
        if not MILESTONE_SKIP_LOGGED:
            MILESTONE_SKIP_LOGGED = True
            print("Aviso de hitos omitido: hace falta MILESTONE_WEBHOOK_URL con https y MILESTONE_WEBHOOK_SECRET.")
        return
    stats = paper_stats()
    now = datetime.now(timezone.utc)
    for milestone in MILESTONES:
        if stats["resolved"] < milestone:
            continue
        with database() as con:
            con.execute(
                "INSERT OR IGNORE INTO paper_milestones(milestone, attempts) VALUES (?, 0)",
                (milestone,),
            )
            row = con.execute(
                "SELECT sent_at, attempts, next_attempt_at, sending_at FROM paper_milestones WHERE milestone=?",
                (milestone,),
            ).fetchone()
        if not row or row["sent_at"]:
            continue
        if row["next_attempt_at"]:
            try:
                due = datetime.fromisoformat(row["next_attempt_at"])
            except ValueError:
                due = now
            if due > now:
                continue
        stale = (now.timestamp() - 120)
        sending_at = row["sending_at"]
        if sending_at:
            try:
                if datetime.fromisoformat(sending_at).timestamp() > stale:
                    continue
            except ValueError:
                pass
        with database() as con:
            claimed = con.execute(
                """UPDATE paper_milestones SET sending_at=?
                   WHERE milestone=? AND sent_at IS NULL
                     AND (sending_at IS NULL OR sending_at < ?)""",
                (now.isoformat(timespec="seconds"), milestone, datetime.fromtimestamp(stale, timezone.utc).isoformat(timespec="seconds")),
            ).rowcount
        if not claimed:
            continue
        try:
            request = urllib.request.Request(
                raw_url,
                data=json.dumps(milestone_payload(stats, milestone)).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + secret,
                },
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=12) as response:
                if response.status >= 300:
                    raise RuntimeError(f"HTTP {response.status}")
            with database() as con:
                con.execute(
                    "UPDATE paper_milestones SET sent_at=?, sending_at=NULL, last_error=NULL WHERE milestone=?",
                    (utc_iso(), milestone),
                )
        except Exception as error:
            attempts = int(row["attempts"] or 0) + 1
            wait = milestone_backoff_seconds(attempts - 1)
            nxt = datetime.fromtimestamp(time.time() + wait, timezone.utc).isoformat(timespec="seconds")
            with database() as con:
                con.execute(
                    """UPDATE paper_milestones
                       SET attempts=?, next_attempt_at=?, sending_at=NULL, last_error=?
                       WHERE milestone=? AND sent_at IS NULL""",
                    (attempts, nxt, str(error)[:180], milestone),
                )


def desk_snapshot() -> dict[str, Any]:
    """Public desk payload for the Flutter clients. Internal model detail stays off this route."""
    barrier = barrier_snapshot()
    start = int(barrier.get("windowStart") or 0)
    market = {"found": False}
    try:
        market = polymarket_event("btc-updown-5m-" + str(start))
    except Exception:
        market = {"found": False}
    board = decision_board()
    windows = 0
    try:
        with database() as con:
            windows = int(con.execute("SELECT COUNT(*) FROM window_log").fetchone()[0])
    except sqlite3.Error:
        windows = 0
    check = barrier.get("priceCheck") or {}
    match = bool(check.get("priceToBeatMatch") and check.get("liveMatch"))
    return {
        "version": APP_VERSION,
        "windowStart": start,
        "elapsed": board.get("elapsed"),
        "secondsLeft": max(0, 300 - int(board.get("elapsed") or 0)),
        "livePrice": barrier.get("livePrice"),
        "priceToBeat": barrier.get("priceToBeat"),
        "priceMatch": match,
        "priceSource": "TWAP Chainlink de 60 s publicado por Polymarket",
        "decision": board.get("decision") or "WAIT",
        "confidence": board.get("confidence"),
        "locked": board.get("locked"),
        "up": market.get("up"),
        "down": market.get("down"),
        "windows": windows,
        "missing": {
            "priceToBeat": barrier.get("priceToBeat") is None,
            "livePrice": barrier.get("livePrice") is None,
            "asks": not (isinstance(market.get("up"), dict) and market["up"].get("ask") is not None and isinstance(market.get("down"), dict) and market["down"].get("ask") is not None),
        },
    }


def decision_board() -> dict[str, Any]:
    now = int(time.time())
    start = now - (now % 300)
    elapsed = now - start
    current = None
    history = []
    lessons = []
    timing = {"commitSecond": decide.DEFAULT_COMMIT_S, "reason": "Sin ajuste todavía."}
    try:
        with database() as con:
            current = con.execute(
                """SELECT window_start, recorded_at, decision, locked, decision_elapsed, confidence, early_lock,
                          price_to_beat, live_price, spot, strike, ask_up, ask_down, p_up, outcome, final_price
                   FROM window_log WHERE window_start=?""",
                (start,),
            ).fetchone()
            posts = con.execute(
                """SELECT p.window_start, p.verdict, p.why, p.payload, w.decision, w.confidence, w.recorded_at,
                          w.decision_elapsed, w.price_to_beat, w.live_price, w.spot, w.strike, w.final_price, w.outcome, w.ask_up, w.ask_down
                   FROM window_postmortem p JOIN window_log w ON w.window_start=p.window_start
                   ORDER BY p.window_start DESC LIMIT 40"""
            ).fetchall()
            timing_row = con.execute("SELECT commit_second, samples, reason, updated_at FROM timing_state WHERE id=1").fetchone()
        parsed = []
        for row in posts:
            try:
                payload = json.loads(row["payload"])
            except (TypeError, json.JSONDecodeError):
                payload = {}
            item = {
                "windowStart": row["window_start"],
                "decision": row["decision"],
                "confidence": row["confidence"],
                "decisionAt": row["recorded_at"],
                "elapsed": row["decision_elapsed"],
                "earlyLock": bool(row["decision_elapsed"] is not None and row["decision_elapsed"] < decide.DEADLINE_S),
                "priceToBeat": row["price_to_beat"] if row["price_to_beat"] is not None else row["strike"],
                "livePrice": row["live_price"] if row["live_price"] is not None else row["spot"],
                "finalPrice": row["final_price"],
                "outcome": row["outcome"],
                "verdict": row["verdict"],
                "why": row["why"],
                "askUp": row["ask_up"],
                "askDown": row["ask_down"],
            }
            history.append(item)
            parsed.append(payload if payload else item)
        lessons = decide.lessons(parsed)
        if timing_row:
            timing = {
                "commitSecond": timing_row["commit_second"],
                "samples": timing_row["samples"],
                "reason": timing_row["reason"],
                "updatedAt": timing_row["updated_at"],
            }
    except sqlite3.Error:
        pass
    locked = bool(current and current["locked"])
    raw_side = None if not current else current["decision"]
    reading = "WAIT" if elapsed < decide.DEADLINE_S else "sin dato"
    confidence = None
    if locked and elapsed < decide.WINDOW_S and raw_side in ("UP", "DOWN"):
        reading = raw_side
        confidence = current["confidence"]
    cycle = last_learn_cycle()
    return {
        "windowStart": start,
        "elapsed": elapsed,
        "deadline": decide.DEADLINE_S,
        "commitSecond": max(decide.DEADLINE_S, int(timing.get("commitSecond", decide.DEFAULT_COMMIT_S))),
        "locked": locked,
        "decision": reading,
        "decisionAt": None if not current else current["recorded_at"],
        "decisionElapsed": None if not current else current["decision_elapsed"],
        "earlyLock": bool(current and current["decision_elapsed"] is not None and current["decision_elapsed"] < decide.DEADLINE_S and locked),
        "confidence": confidence,
        "priceToBeat": None if not current else (current["price_to_beat"] if current["price_to_beat"] is not None else current["strike"]),
        "livePrice": None if not current else (current["live_price"] if current["live_price"] is not None else current["spot"]),
        "askUp": None if not current else current["ask_up"],
        "askDown": None if not current else current["ask_down"],
        "pending": not locked,
        "history": history,
        "lessons": lessons,
        "timing": timing,
        "learnCycle": cycle,
        "learnLine": learn_cycle.cycle_line(cycle),
    }


def model_summary() -> dict[str, Any]:
    try:
        with database() as con:
            rows = con.execute(
                """SELECT f.window_start, f.p_learned, f.p_market, f.ask_up, f.ask_down, f.outcome, f.predicted_at, f.learned_at,
                          w.decision, w.shadow_side
                   FROM model_forecast f LEFT JOIN window_log w ON w.window_start=f.window_start
                   ORDER BY f.window_start ASC"""
            ).fetchall()
            state = con.execute("SELECT windows_learned, updated_at FROM model_state WHERE id=1").fetchone()
    except sqlite3.Error:
        rows = []
        state = None
    stats = learn.evaluate([dict(row) for row in rows])
    stats["updatedAt"] = None if not state else state["updated_at"]
    stats["windowsLearned"] = int(state["windows_learned"]) if state else stats["windowsLearned"]
    meta = pretrained_meta()
    stats["modelVersion"] = meta.get("algorithmVersion")
    stats["modelHash"] = meta.get("sha256")
    current = None
    try:
        with database() as con:
            current = con.execute(
                "SELECT p_learned, p_market, ask_up, ask_down FROM model_forecast ORDER BY window_start DESC LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        current = None
    if current:
        stats["pLearned"] = current["p_learned"]
        stats["pMarket"] = current["p_market"]
        stats["side"] = None
        try:
            with database() as con:
                lock = con.execute(
                    "SELECT decision, locked FROM window_log WHERE window_start=(SELECT MAX(window_start) FROM window_log)"
                ).fetchone()
            if lock and lock["locked"] and lock["decision"] in ("UP", "DOWN"):
                stats["side"] = lock["decision"]
        except sqlite3.Error:
            stats["side"] = None
    else:
        stats["pLearned"] = None
        stats["pMarket"] = None
        stats["side"] = None
    return stats


def sync_learner() -> None:
    """Store a forecast before using the outcome, then update once per resolved window."""
    with database() as con:
        state = con.execute("SELECT weights, windows_learned FROM model_state WHERE id=1").fetchone()
        weights = learn.loads(None if not state else state["weights"])
        seen = 0 if not state else int(state["windows_learned"])
        rows = con.execute(
            """SELECT window_start, recorded_at, strike, price_to_beat, spot, p_up, ask_up, ask_down,
                      bid_up, bid_down, spread_up, outcome, decision, locked, confidence,
                      decision_elapsed, live_price, final_price, features, missed
               FROM window_log ORDER BY window_start ASC"""
        ).fetchall()
        changed = False
        for row in rows:
            item = dict(row)
            if not item.get("locked") or item.get("missed"):
                continue
            forecast = con.execute(
                "SELECT learned_at, features FROM model_forecast WHERE window_start=?",
                (item["window_start"],),
            ).fetchone()
            if forecast is None:
                if item.get("p_up") is None:
                    continue
                feats = learn.features(item)
                if item.get("features"):
                    try:
                        stored = json.loads(item["features"])
                        if isinstance(stored, list) and len(stored) == learn.FEATURE_COUNT:
                            feats = stored
                    except (TypeError, json.JSONDecodeError):
                        pass
                p_learned = item.get("p_up")
                if p_learned is None:
                    p_learned = learn.predict(weights, feats, learn.market_prob(item), seen)
                con.execute(
                    """INSERT OR IGNORE INTO model_forecast(
                        window_start, predicted_at, p_learned, p_market, features, ask_up, ask_down, outcome, learned_at
                    ) VALUES (?,?,?,?,?,?,?,?,NULL)""",
                    (
                        item["window_start"],
                        learn.utc_now(),
                        p_learned,
                        learn.market_prob(item),
                        learn.dumps(feats),
                        item.get("ask_up"),
                        item.get("ask_down"),
                        item.get("outcome"),
                    ),
                )
                forecast = con.execute(
                    "SELECT learned_at, features FROM model_forecast WHERE window_start=?",
                    (item["window_start"],),
                ).fetchone()
                changed = True
            if item.get("outcome") in ("UP", "DOWN") and forecast and forecast["learned_at"] is None:
                claimed = con.execute(
                    "UPDATE model_forecast SET outcome=?, learned_at=? WHERE window_start=? AND learned_at IS NULL",
                    (item["outcome"], learn.utc_now(), item["window_start"]),
                ).rowcount
                if not claimed:
                    continue
                try:
                    feats = json.loads(forecast["features"])
                except (TypeError, json.JSONDecodeError):
                    feats = None
                if not isinstance(feats, list) or len(feats) != learn.FEATURE_COUNT:
                    feats = learn.features(item)
                side = item.get("decision") if item.get("decision") in ("UP", "DOWN", "ABSTENERSE") else "ABSTENERSE"
                pnl = decide.locked_pnl(side, item["outcome"], item.get("ask_up"), item.get("ask_down"), learn.fee_cost)
                report = decide.postmortem(
                    side=side,
                    outcome=item["outcome"],
                    p_up=item.get("p_up"),
                    p_market=learn.market_prob(item),
                    confidence=item.get("confidence"),
                    decision_at=item.get("recorded_at"),
                    elapsed=item.get("decision_elapsed"),
                    price_to_beat=item.get("price_to_beat"),
                    live_price=item.get("live_price") if item.get("live_price") is not None else item.get("spot"),
                    final_price=item.get("final_price"),
                    ask_up=item.get("ask_up"),
                    ask_down=item.get("ask_down"),
                    weights=weights,
                    feats=feats,
                    pnl=pnl,
                )
                con.execute(
                    """INSERT OR IGNORE INTO window_postmortem(window_start, created_at, verdict, why, payload)
                       VALUES (?,?,?,?,?)""",
                    (item["window_start"], learn.utc_now(), report["verdict"], report["why"], decide.dumps(report)),
                )
                changed = True
            elif item.get("outcome") and forecast:
                con.execute(
                    "UPDATE model_forecast SET outcome=? WHERE window_start=? AND outcome IS NULL",
                    (item["outcome"], item["window_start"]),
                )
        missing = con.execute(
            """SELECT w.window_start, w.recorded_at, w.decision, w.confidence, w.decision_elapsed, w.price_to_beat,
                      w.live_price, w.spot, w.final_price, w.outcome, w.ask_up, w.ask_down, w.bid_up, w.bid_down,
                      w.p_up, w.strike, w.features, f.features AS forecast_features, f.p_learned, f.p_market
               FROM window_log w
               LEFT JOIN model_forecast f ON f.window_start=w.window_start
               LEFT JOIN window_postmortem p ON p.window_start=w.window_start
               WHERE w.locked=1 AND w.outcome IN ('UP','DOWN') AND p.window_start IS NULL"""
        ).fetchall()
        for row in missing:
            item = dict(row)
            try:
                feats = json.loads(item.get("features") or item.get("forecast_features") or "[]")
            except (TypeError, json.JSONDecodeError):
                feats = []
            if not isinstance(feats, list) or len(feats) != learn.FEATURE_COUNT:
                feats = learn.features(item)
            side = item.get("decision") if item.get("decision") in ("UP", "DOWN", "ABSTENERSE") else "ABSTENERSE"
            report = decide.postmortem(
                side=side,
                outcome=item["outcome"],
                p_up=item.get("p_learned") if item.get("p_learned") is not None else item.get("p_up"),
                p_market=item.get("p_market") if item.get("p_market") is not None else learn.market_prob(item),
                confidence=item.get("confidence"),
                decision_at=item.get("recorded_at"),
                elapsed=item.get("decision_elapsed"),
                price_to_beat=item.get("price_to_beat"),
                live_price=item.get("live_price") if item.get("live_price") is not None else item.get("spot"),
                final_price=item.get("final_price"),
                ask_up=item.get("ask_up"),
                ask_down=item.get("ask_down"),
                weights=weights,
                feats=feats,
                pnl=decide.locked_pnl(side, item["outcome"], item.get("ask_up"), item.get("ask_down"), learn.fee_cost),
            )
            con.execute(
                """INSERT OR IGNORE INTO window_postmortem(window_start, created_at, verdict, why, payload)
                   VALUES (?,?,?,?,?)""",
                (item["window_start"], learn.utc_now(), report["verdict"], report["why"], decide.dumps(report)),
            )
            changed = True
        if state is None:
            con.execute(
                """INSERT INTO model_state(id, weights, windows_learned, updated_at) VALUES (1,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET weights=excluded.weights, windows_learned=excluded.windows_learned, updated_at=excluded.updated_at""",
                (learn.dumps(weights), seen, learn.utc_now()),
            )
        _refresh_timing(con)
    maybe_learn_cycle()


def last_learn_cycle() -> dict[str, Any] | None:
    try:
        with database() as con:
            row = con.execute(
                "SELECT payload FROM learn_cycle ORDER BY id DESC LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except (TypeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _live_learn_rows() -> list[dict[str, Any]]:
    with database() as con:
        rows = con.execute(
            """SELECT w.window_start, w.recorded_at, w.strike, w.price_to_beat, w.spot, w.live_price,
                      w.final_price, w.p_up, w.ask_up, w.ask_down, w.bid_up, w.bid_down, w.spread_up,
                      w.outcome, w.decision, w.confidence, w.features, w.missed, p.verdict, p.why
               FROM window_log w
               LEFT JOIN window_postmortem p ON p.window_start=w.window_start
               WHERE w.outcome IN ('UP','DOWN')
               ORDER BY w.window_start ASC"""
        ).fetchall()
    return [dict(row) for row in rows]


def maybe_learn_cycle() -> dict[str, Any] | None:
    """Cada 5 ventanas cerradas, o en el primer arranque con las ventanas ya guardadas."""
    rows = _live_learn_rows()
    if not rows:
        return None
    with database() as con:
        state = con.execute(
            "SELECT analyzed_through, first_cycle_done FROM learn_state WHERE id=1"
        ).fetchone()
        model = con.execute("SELECT weights, windows_learned, low_conviction_blend FROM model_state WHERE id=1").fetchone()
    first = state is None or int(state["first_cycle_done"] or 0) == 0
    analyzed = 0 if not state or state["analyzed_through"] is None else int(state["analyzed_through"])
    fresh = [row for row in rows if int(row["window_start"]) > analyzed]
    if not first and len(fresh) < learn_cycle.BATCH:
        return None
    weights = learn.loads(None if not model else model["weights"])
    seen = 0 if not model else int(model["windows_learned"])
    blend = bool(model and model["low_conviction_blend"])
    batch = rows if first else fresh
    # El holdout reciente sale de las ventanas en vivo ya puntuables. El lote nuevo
    # entra en el análisis; el ajuste no ve las 5 más recientes.
    result = learn_cycle.run_cycle(
        weights=weights,
        seen=seen,
        live_rows=rows if first else ( [row for row in rows if int(row["window_start"]) <= analyzed] + fresh ),
        first=first,
        blend=blend,
    )
    if not first:
        result["windowsAnalyzed"] = len(batch)
        result["analysis"] = learn_cycle.analyze(batch, weights)
    stored = dict(result)
    stored.pop("weights", None)
    stored.pop("candidateWeights", None)
    stored.pop("previousWeights", None)
    through = max(int(row["window_start"]) for row in rows)
    with database() as con:
        cur = con.execute(
            """INSERT INTO learn_cycle(created_at, windows_analyzed, accepted, reason, payload)
               VALUES (?,?,?,?,?)""",
            (result["at"], result["windowsAnalyzed"], 1 if result["accepted"] else 0, result["reason"], json.dumps(stored)),
        )
        cycle_id = cur.lastrowid
        con.execute(
            """INSERT INTO model_version(created_at, weights, windows_learned, accepted, cycle_id, low_conviction_blend)
               VALUES (?,?,?,?,?,?)""",
            (result["at"], learn.dumps(result["candidateWeights"]), int(result["candidateSeen"]), 1 if result["accepted"] else 0, cycle_id, 1 if result.get("candidateBlend") else 0),
        )
        version_id = con.execute("SELECT MAX(id) FROM model_version").fetchone()[0]
        if result["accepted"]:
            con.execute(
                """INSERT INTO model_state(id, weights, windows_learned, updated_at, low_conviction_blend) VALUES (1,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET weights=excluded.weights, windows_learned=excluded.windows_learned, updated_at=excluded.updated_at, low_conviction_blend=excluded.low_conviction_blend""",
                (learn.dumps(result["weights"]), int(result["seen"]), learn.utc_now(), 1 if result.get("blend") else 0),
            )
        con.execute(
            """INSERT INTO learn_state(id, analyzed_through, first_cycle_done, active_version) VALUES (1,?,?,?)
               ON CONFLICT(id) DO UPDATE SET analyzed_through=excluded.analyzed_through,
                 first_cycle_done=1, active_version=CASE WHEN ? THEN excluded.active_version ELSE learn_state.active_version END""",
            (through, 1, version_id if result["accepted"] else None, 1 if result["accepted"] else 0),
        )
        for row in batch:
            if not row.get("missed"):
                continue
            why = "Ventana cerrada sin decisión. Resultado " + str(row.get("outcome")) + "."
            con.execute(
                """INSERT OR IGNORE INTO window_postmortem(window_start, created_at, verdict, why, payload)
                   VALUES (?,?,?,?,?)""",
                (row["window_start"], learn.utc_now(), "abstain-miss", why, json.dumps({"verdict": "abstain-miss", "why": why, "missed": True})),
            )
    collector_log(
        ("ciclo aceptado" if result["accepted"] else "ciclo rechazado")
        + f" · {result['windowsAnalyzed']} ventanas · {result['reason']}"
    )
    return stored


def restore_previous_model() -> bool:
    """Vuelve a la versión aceptada anterior, si existe."""
    with database() as con:
        rows = con.execute(
            "SELECT id, weights, windows_learned, low_conviction_blend FROM model_version WHERE accepted=1 ORDER BY id DESC LIMIT 2"
        ).fetchall()
        if len(rows) < 2:
            return False
        previous = rows[1]
        con.execute(
            """INSERT INTO model_state(id, weights, windows_learned, updated_at, low_conviction_blend) VALUES (1,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET weights=excluded.weights, windows_learned=excluded.windows_learned, updated_at=excluded.updated_at, low_conviction_blend=excluded.low_conviction_blend""",
            (previous["weights"], int(previous["windows_learned"]), learn.utc_now(), int(previous["low_conviction_blend"] or 0)),
        )
        con.execute(
            "UPDATE learn_state SET active_version=? WHERE id=1",
            (previous["id"],),
        )
    return True


def _refresh_timing(con: sqlite3.Connection) -> None:
    resolved = con.execute(
        "SELECT window_start, outcome FROM window_log WHERE outcome IN ('UP','DOWN') AND COALESCE(missed, 0)=0 ORDER BY window_start ASC"
    ).fetchall()
    samples = []
    for row in resolved:
        ticks = con.execute(
            "SELECT elapsed, side, shadow_side, ask_up, ask_down, p_up FROM window_tick WHERE window_start=? ORDER BY elapsed ASC",
            (row["window_start"],),
        ).fetchall()
        packed = []
        for tick in ticks:
            shadow = tick["shadow_side"] if tick["shadow_side"] in ("UP", "DOWN", "ABSTENERSE") else _shadow_from_forecast(tick["p_up"], tick["ask_up"], tick["ask_down"], 0)
            packed.append({
                "elapsed": tick["elapsed"],
                "side": shadow,
                "shadow": shadow,
                "pnl": decide.locked_pnl(shadow, row["outcome"], tick["ask_up"], tick["ask_down"], learn.fee_cost),
            })
        if packed:
            samples.append({"outcome": row["outcome"], "ticks": packed})
    choice = decide.choose_timing(samples)
    con.execute(
        """INSERT INTO timing_state(id, commit_second, samples, reason, updated_at) VALUES (1,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET commit_second=excluded.commit_second, samples=excluded.samples,
             reason=excluded.reason, updated_at=excluded.updated_at""",
        (choice["commitSecond"], choice.get("samples") or 0, choice.get("reason"), learn.utc_now()),
    )


COLLECTOR_BEAT = time.time()
COLLECTOR_LOG_AT = 0.0
LOOP_THREAD: threading.Thread | None = None


def official_resolution(start: int) -> tuple[str | None, str | None, float | None, float | None]:
    official = official_window(start)
    final = official.get("finalPrice")
    beat = official.get("priceToBeat")
    if final is not None and beat is not None:
        return ("UP" if final >= beat else "DOWN"), "gamma-eventMetadata", final, beat
    payload = gamma_events("btc-updown-5m-" + str(start))
    if payload:
        markets = payload[0].get("markets") or []
        if markets:
            outcome = _outcome_from_market(markets[0])
            if outcome:
                return outcome, "gamma-outcomePrices", final, beat
    return None, None, final, beat


def backfill_missed_windows(budget_s: float = 1.6) -> int:
    """Fill resolved windows the live loop never locked. They do not count as decisions."""
    deadline = time.time() + budget_s
    now = int(time.time())
    current = now - (now % 300)
    floor = current - 7 * 86400
    with database() as con:
        bounds = con.execute(
            "SELECT MIN(window_start), MAX(window_start) FROM window_log WHERE COALESCE(missed, 0)=0"
        ).fetchone()
        if not bounds or bounds[0] is None:
            return 0
        floor = max(floor, int(bounds[0]))
        have = {
            int(row[0])
            for row in con.execute(
                "SELECT window_start FROM window_log WHERE window_start>=? AND window_start<?",
                (floor, current),
            )
        }
    filled = 0
    start = floor
    while start < current and time.time() < deadline:
        if start not in have:
            try:
                outcome, source, final, beat = official_resolution(start)
            except Exception:
                start += 300
                continue
            if outcome:
                with database() as con:
                    con.execute(
                        """INSERT OR IGNORE INTO window_log(
                            window_start, recorded_at, strike, strike_source, decision, outcome, resolved_at,
                            resolution_source, price_to_beat, final_price, locked, shadow_side, missed
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,1,'ABSTENERSE',1)""",
                        (
                            start, utc_iso(), beat, "gamma-backfill", "ABSTENERSE", outcome, utc_iso(),
                            "missed-no-decision:" + (source or "gamma"), beat, final,
                        ),
                    )
                filled += 1
        start += 300
    return filled


def collector_log(message: str) -> None:
    print(time.strftime("%H:%M:%S", time.gmtime()) + " UTC · " + message, flush=True)


def collector_cycle() -> None:
    refresh_twap_samples()
    record_paper_window()
    if claim_collector_lease():
        filled = backfill_missed_windows()
        sync_learner()
        write_paper_csv()
        if filled:
            collector_log(f"ventanas perdidas rellenadas sin decisión: {filled}")
    now = int(time.time())
    mark_paper_cron(now - (now % 300))
    notify_milestones()


LOCK_SNAP: dict[str, Any] | None = None


def remember_lock_snap(start: int, barrier: dict[str, Any], market: float | None, side: str | None, confidence: float | None) -> None:
    global LOCK_SNAP
    LOCK_SNAP = {
        "start": start,
        "pUp": barrier.get("pUp"),
        "live": barrier.get("livePrice"),
        "beat": barrier.get("priceToBeat"),
        "sigma": barrier.get("sigma1m"),
        "market": market,
        "side": side,
        "confidence": confidence,
    }


def clock_lock_once() -> None:
    """Bloquea con el reloj de la ventana y el último dato ya leído. No espera al siguiente sondeo."""
    snap = LOCK_SNAP
    if not snap:
        return
    now = time.time()
    start = int(now) - (int(now) % 300)
    if int(snap["start"]) != start:
        return
    elapsed = decide.clock_elapsed(now, start)
    if elapsed >= decide.WINDOW_S:
        return
    if not claim_collector_lease():
        return
    picked_side, picked_confidence = snap.get("side"), snap.get("confidence")
    with PAPER_LOCK:
        with database() as con:
            row = con.execute("SELECT locked, decision FROM window_log WHERE window_start=?", (start,)).fetchone()
            already = bool(row and row["locked"] and row["decision"] in ("UP", "DOWN"))
            side, confidence, early = decide.next_lock(
                elapsed, already, snap.get("pUp"), snap.get("live"), snap.get("beat"),
                snap.get("sigma"), snap.get("market"), picked_side, picked_confidence,
            )
            if not side:
                return
            if row:
                con.execute(
                    """UPDATE window_log SET locked=1, decision=?, candidate=?, decision_elapsed=?, confidence=?,
                       live_price=COALESCE(live_price, ?), early_lock=?, price_to_beat=COALESCE(price_to_beat, ?)
                       WHERE window_start=? AND (locked=0 OR decision NOT IN ('UP','DOWN'))""",
                    (side, side, float(elapsed), confidence, snap.get("live"), 1 if early else 0, snap.get("beat"), start),
                )
            else:
                con.execute(
                    """INSERT OR IGNORE INTO window_log(
                        window_start, recorded_at, strike_source, spot, candidate, decision, locked, decision_elapsed, confidence,
                        live_price, price_to_beat, early_lock
                    ) VALUES (?,?,?,?,?,?,1,?,?,?,?,?)""",
                    (start, utc_iso(), "polymarket", snap.get("live"), side, side, float(elapsed), confidence, snap.get("live"), snap.get("beat"), 1 if early else 0),
                )


def clock_lock_loop() -> None:
    armed = None
    while True:
        try:
            clock_lock_once()
        except Exception as exc:
            collector_log("reloj de bloqueo: " + str(exc)[:160])
        now = time.time()
        start = int(now) - (int(now) % 300)
        target = start + decide.DEADLINE_S
        if armed != start and now < target:
            armed = start
        delay = 0.1
        if now < target:
            delay = min(0.1, max(0.01, target - now))
        time.sleep(delay)


def background_loop() -> None:
    global COLLECTOR_BEAT, COLLECTOR_LOG_AT
    while True:
        started = time.time()
        try:
            collector_cycle()
        except Exception as exc:
            collector_log("collector: " + str(exc)[:180])
        COLLECTOR_BEAT = time.time()
        if COLLECTOR_BEAT - COLLECTOR_LOG_AT >= 60:
            try:
                with database() as con:
                    recorded = con.execute("SELECT COUNT(*) FROM window_log WHERE COALESCE(missed, 0)=0").fetchone()[0]
                    missed = con.execute("SELECT COUNT(*) FROM window_log WHERE COALESCE(missed, 0)=1").fetchone()[0]
                collector_log(f"latido · grabadas {recorded} · perdidas sin decisión {missed}")
            except Exception as exc:
                collector_log("latido: " + str(exc)[:120])
            COLLECTOR_LOG_AT = COLLECTOR_BEAT
        if time.time() - started > 12:
            collector_log(f"ciclo lento: {time.time() - started:.1f}s")
        time.sleep(2)


def watchdog_loop() -> None:
    global LOOP_THREAD, COLLECTOR_BEAT
    while True:
        time.sleep(8)
        age = time.time() - COLLECTOR_BEAT
        alive = LOOP_THREAD is not None and LOOP_THREAD.is_alive()
        if age <= 45 and alive:
            continue
        collector_log(f"watchdog: sin latido desde hace {age:.0f}s; el bucle {'sigue vivo' if alive else 'se detuvo'}")
        if not alive:
            LOOP_THREAD = threading.Thread(target=background_loop, name="paper-twap", daemon=True)
            LOOP_THREAD.start()
            COLLECTOR_BEAT = time.time()
            collector_log("watchdog: bucle del colector reiniciado")


def enqueue_comment_email(comment_id: int, name: str, email: str, message: str, created_at: str) -> None:
    def worker():
        sent = False
        try:
            sent = send_comment_email(name, email, message, created_at)
        except Exception:
            sent = False
        try:
            with database() as con:
                con.execute("UPDATE comments SET email_sent=? WHERE id=?", (1 if sent else 0, comment_id))
        except Exception:
            pass
    threading.Thread(target=worker, name="comment-email", daemon=True).start()


def one_line(value: str, limit: int) -> str:
    return re.sub(r"[\r\n\x00]+", " ", value).strip()[:limit]


def constant_str_eq(left: str, right: str) -> bool:
    # Hash de longitud fija: compare_digest no revela ni falla si las cadenas miden distinto.
    return hmac.compare_digest(hashlib.sha256(left.encode("utf-8")).digest(), hashlib.sha256(right.encode("utf-8")).digest())


def admin_secret_ok() -> bool:
    return bool(ADMIN_SECRET) and len(ADMIN_SECRET) >= MIN_ADMIN_SECRET_LEN and ADMIN_SECRET != "GENERA_UN_SECRETO_ALEATORIO_DE_32_O_MAS_CARACTERES"


def session_signature(expiry_s: str, secret: str | None = None) -> str:
    key = (ADMIN_SECRET if secret is None else secret).encode()
    message = f"{expiry_s}|{ADMIN_SESSION_VERSION}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def admin_password_ok() -> bool:
    return bool(ADMIN_PASSWORD) and ADMIN_PASSWORD not in {"CAMBIA_ESTA_CONTRASENA_LARGA", "admin", "password", "changeme"}


def prune_comment_attempts(now: float) -> None:
    stale = [key for key, stamps in COMMENT_ATTEMPTS.items() if not stamps or now - stamps[-1] >= 900]
    for key in stale:
        COMMENT_ATTEMPTS.pop(key, None)
    overflow = len(COMMENT_ATTEMPTS) - 8000
    if overflow > 0:
        ranked = sorted(COMMENT_ATTEMPTS.items(), key=lambda item: item[1][-1] if item[1] else 0)
        for key, _ in ranked[:overflow]:
            COMMENT_ATTEMPTS.pop(key, None)


def allow_attempt(store: dict[str, list[float]], key: str, now: float, limit: int, window: int) -> bool:
    with RATE_LOCK:
        attempts = [stamp for stamp in store.get(key, []) if now - stamp < window]
        if len(attempts) >= limit:
            store[key] = attempts
            return False
        attempts.append(now)
        store[key] = attempts
        return True


def send_comment_email(name: str, email: str, message: str, created_at: str) -> bool:
    if not (SMTP_HOST and SMTP_FROM and SMTP_TO):
        return False
    msg = EmailMessage()
    msg["Subject"] = "Comentario de 5TC — " + created_at
    msg["From"] = one_line(SMTP_FROM, 200)
    msg["To"] = one_line(SMTP_TO, 200)
    safe_email = one_line(email, 120)
    if safe_email:
        msg["Reply-To"] = safe_email
    msg.set_content(
        "Nuevo comentario recibido desde 5TC.\n\n"
        f"Nombre/alias: {name or 'No indicado'}\n"
        f"Correo de respuesta: {email or 'No indicado'}\n"
        f"Fecha UTC: {created_at}\n\n"
        "Comentario:\n"
        f"{message}\n"
    )
    if SMTP_USE_SSL:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=12) as smtp:
            if SMTP_USER:
                smtp.login(SMTP_USER, SMTP_PASSWORD)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=12) as smtp:
            smtp.ehlo()
            if SMTP_USE_TLS:
                smtp.starttls()
                smtp.ehlo()
            if SMTP_USER:
                smtp.login(SMTP_USER, SMTP_PASSWORD)
            smtp.send_message(msg)
    return True


class Handler(SimpleHTTPRequestHandler):
    server_version = "5TC/2.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        path = urllib.parse.urlparse(self.path).path
        dynamic = path.startswith("/api/") or path in ("", "/") or path.endswith(".html")
        self.send_header("Cache-Control", "no-store" if dynamic else "public, max-age=300")
        super().end_headers()

    def list_directory(self, path):
        self.send_error(403, "Directory listing disabled")
        return None

    def translate_path(self, path):
        # No se exponen archivos internos, bases de datos ni secretos.
        translated = Path(super().translate_path(path)).resolve()
        try:
            translated.relative_to(ROOT)
        except ValueError:
            return str(ROOT / "__blocked__")
        relative = translated.relative_to(ROOT)
        if any(part.startswith(".") for part in relative.parts):
            return str(ROOT / "__blocked__")
        if any(part in ("data", "tests", "__pycache__", "node_modules", ".next", ".pglite", "lib", "app", "migrations", "scripts", "cursor", "brain", "client") for part in relative.parts):
            return str(ROOT / "__blocked__")
        if any(part in ("model", "docs") for part in relative.parts):
            return str(ROOT / "__blocked__")
        if translated.suffix.lower() in (".py", ".md", ".sqlite3", ".db", ".log", ".mjs", ".sql", ".json", ".sha256", ".csv", ".env"):
            return str(ROOT / "__blocked__")
        return str(translated)

    def _host_allowed(self) -> bool:
        if ALLOW_ANY_HOST:
            return True
        raw = self.headers.get("Host", "").strip().lower()
        if raw.startswith("["):
            host = raw.split("]", 1)[0] + "]"
        else:
            host = raw.split(":", 1)[0]
        return bool(host) and host in ALLOWED_HOSTS

    def _send_static(self):
        path = Path(self.translate_path(self.path))
        if path.is_dir():
            path = path / "index.html"
        if not path.is_file():
            return super().do_GET()
        raw = path.read_bytes()
        ctype = self.guess_type(str(path))
        compressed = False
        if "gzip" in self.headers.get("Accept-Encoding", "") and path.suffix.lower() in {".html", ".css", ".js", ".json", ".svg", ".txt"}:
            raw = gzip.compress(raw, compresslevel=6)
            compressed = True
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if compressed:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _json(self, status: int, payload: dict[str, Any], extra_headers: dict[str, str] | None = None):
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self, max_bytes=12000) -> dict[str, Any]:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Content-Length no válido")
        if n < 1 or n > max_bytes:
            raise ValueError("Tamaño de solicitud no válido")
        payload = json.loads(self.rfile.read(n).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("JSON no válido")
        return payload

    def _client_ip(self) -> str:
        # Solo detrás de un proxy de confianza se lee X-Forwarded-For. Si no, cualquiera falsearía la IP.
        if TRUST_PROXY:
            forwarded = self.headers.get("X-Forwarded-For", "")
            first = forwarded.split(",")[0].strip()
            if first:
                return first[:80]
        return self.client_address[0]

    def _fingerprint(self) -> tuple[str, str]:
        now = datetime.now(timezone.utc)
        day = now.strftime("%Y-%m-%d")
        ip = self._client_ip()
        agent = self.headers.get("User-Agent", "")[:300]
        digest = hashlib.sha256(visitor_salt() + (ip + "|" + agent).encode("utf-8", "ignore")).hexdigest()
        return day, digest

    def _admin_cookie(self) -> str | None:
        raw = self.headers.get("Cookie", "")
        cookie = SimpleCookie()
        try: cookie.load(raw)
        except Exception: return None
        morsel = cookie.get("5tc_admin")
        if not morsel: return None
        try:
            expiry_s, sig = morsel.value.split(".", 1)
            expiry = int(expiry_s)
        except (ValueError, TypeError): return None
        secret = ADMIN_SECRET
        if not admin_secret_ok() or expiry < int(time.time()) or expiry > int(time.time()) + 13 * 3600:
            return None
        expected = session_signature(expiry_s, secret)
        return sig if hmac.compare_digest(sig, expected) else None

    def do_GET(self):
        if not self._host_allowed():
            return self.send_error(403, "Host not allowed. Configure ALLOWED_HOSTS.")
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path == "/api/desk":
                return self._json(200, desk_snapshot())
            if parsed.path == "/api/health":
                return self._json(200, {"ok": True, "app": "5TC", "version": APP_VERSION, "auth": "password", "time": utc_iso()})
            if parsed.path == "/api/background":
                return self._json(200, {
                    "supported": False,
                    "platform": "web",
                    "enabled": False,
                    "note": "En la web solo funciona mientras la pestaña esté abierta.",
                })
            if parsed.path == "/api/news":
                return self._json(200, gdelt_news())
            if parsed.path == "/api/macro":
                return self._json(200, macro_calendar())
            if parsed.path == "/api/futures":
                return self._json(200, futures_context())
            if parsed.path == "/api/fng":
                return self._json(200, fear_greed())
            if parsed.path == "/api/polymarket":
                slug = (query.get("slug") or [""])[0]
                return self._json(200, polymarket_event(slug))
            if parsed.path == "/api/twap":
                return self._json(200, barrier_snapshot())
            if parsed.path == "/api/geoblock":
                return self._json(200, geoblock_status())
            if parsed.path == "/api/paper":
                threading.Thread(target=record_paper_window, name="paper-get", daemon=True).start()
                return self._json(200, paper_summary())
            if parsed.path == "/api/paper/stats":
                if not PAPER_STATS_TOKEN:
                    return self._json(503, {"error": "PAPER_STATS_TOKEN no está configurado."})
                provided = self.headers.get("X-Paper-Stats-Token", "")
                if not stats_token_ok(provided):
                    return self._json(401, {"error": "Token de estadísticas no válido."})
                return self._json(200, paper_stats())
            if parsed.path == "/api/cron/paper":
                expected = os.environ.get("CRON_SECRET", "").strip()
                if not expected:
                    return self._json(503, {"error": "CRON_SECRET no está configurado."})
                header = self.headers.get("Authorization", "")
                provided = header[7:].strip() if header.lower().startswith("bearer ") else ""
                if not cron_secret_ok(provided):
                    return self._json(401, {"error": "Cron no autorizado."})
                record_paper_window()
                now = int(time.time())
                mark_paper_cron(now - (now % 300))
                return self._json(200, {"ok": True, "recorded": True})
            if parsed.path == "/api/paper.csv":
                raw = paper_csv().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename=5tc-paper.csv")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if parsed.path == "/api/admin/stats":
                if not self._admin_cookie():
                    return self._json(401, {"error": "Sesión privada no válida."})
                with database() as con:
                    total_views = con.execute("SELECT COUNT(*) FROM page_views").fetchone()[0]
                    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    unique_today = con.execute("SELECT COUNT(*) FROM unique_visitors WHERE day=?", (today,)).fetchone()[0]
                    unique_total = con.execute("SELECT COUNT(DISTINCT visitor_hash) FROM unique_visitors").fetchone()[0]
                    today_views = con.execute("SELECT COUNT(*) FROM page_views WHERE day=?", (today,)).fetchone()[0]
                    total_comments = con.execute("SELECT COUNT(*) FROM comments").fetchone()[0]
                    comments = con.execute("SELECT name,email,message,created_at,email_sent FROM comments ORDER BY id DESC LIMIT 30").fetchall()
                return self._json(200, {"total_views": total_views, "unique_total": unique_total, "unique_today": unique_today, "today_views": today_views, "total_comments": total_comments, "comments": [dict(r) for r in comments]})
            return self._send_static()
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except urllib.error.HTTPError as e:
            return self._json(502, {"error": f"Proveedor externo HTTP {e.code}"})
        except Exception as e:
            # No se filtran URLs internas ni trazas al cliente.
            return self._json(502, {"error": "Fuente externa temporalmente no disponible: " + type(e).__name__})

    def do_POST(self):
        if not self._host_allowed():
            return self.send_error(403, "Host not allowed. Configure ALLOWED_HOSTS.")
        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/visit":
                day, fingerprint = self._fingerprint()
                created = utc_iso()
                with database() as con:
                    con.execute("INSERT INTO page_views(day,visitor_hash,created_at) VALUES(?,?,?)", (day, fingerprint, created))
                    con.execute("INSERT OR IGNORE INTO unique_visitors(day,visitor_hash,first_seen) VALUES(?,?,?)", (day, fingerprint, created))
                return self._json(202, {"ok": True})
            if path == "/api/comments":
                payload = self._read_json(9000)
                if str(payload.get("website", "")).strip():
                    return self._json(202, {"ok": True, "email_sent": False})
                name = one_line(str(payload.get("name", "")), 60)
                email = one_line(str(payload.get("email", "")), 120)
                message = str(payload.get("message", "")).replace("\x00", "").strip()
                if len(message) < 12 or len(message) > 2000:
                    return self._json(400, {"error": "El comentario debe tener entre 12 y 2000 caracteres."})
                if email and not re.fullmatch(r"[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+", email):
                    return self._json(400, {"error": "El correo indicado no parece válido."})
                now = time.time()
                prune_comment_attempts(now)
                ip_key = self._client_ip()
                if not allow_attempt(COMMENT_ATTEMPTS, ip_key, now, 4, 900):
                    return self._json(429, {"error": "Límite temporal alcanzado. Prueba más tarde."})
                created = utc_iso()
                with database() as con:
                    cursor = con.execute("INSERT INTO comments(name,email,message,created_at,email_sent) VALUES(?,?,?,?,0)", (name, email, message, created))
                    comment_id = cursor.lastrowid
                enqueue_comment_email(comment_id, name, email, message, created)
                return self._json(201, {"ok": True, "email_sent": False, "stored": True, "email_queued": bool(SMTP_HOST)})
            if path == "/api/admin/login":
                payload = self._read_json(3000)
                ip_key = self._client_ip()
                now = time.time()
                with RATE_LOCK:
                    recent = [stamp for stamp in LOGIN_ATTEMPTS.get(ip_key, []) if now - stamp < LOGIN_LOCK_SECONDS]
                    if len(recent) >= LOGIN_MAX_ATTEMPTS:
                        LOGIN_ATTEMPTS[ip_key] = recent
                        return self._json(429, {"error": "Demasiados intentos. Acceso bloqueado temporalmente."})
                    LOGIN_ATTEMPTS[ip_key] = recent
                if not admin_password_ok():
                    return self._json(503, {"error": "Configura ADMIN_PASSWORD con una contraseña propia; no uses el valor de ejemplo."})
                if not admin_secret_ok():
                    return self._json(503, {"error": "Configura ADMIN_SESSION_SECRET con al menos 32 caracteres. La contraseña no se usa como clave de firma."})
                provided = str(payload.get("password", ""))
                if not constant_str_eq(provided, ADMIN_PASSWORD):
                    with RATE_LOCK:
                        LOGIN_ATTEMPTS.setdefault(ip_key, []).append(now)
                    return self._json(401, {"error": "Contraseña incorrecta."})
                with RATE_LOCK:
                    LOGIN_ATTEMPTS.pop(ip_key, None)
                expiry = str(int(time.time()) + 12 * 3600)
                sig = session_signature(expiry)
                secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "").lower() == "https" else ""
                cookie = f"5tc_admin={expiry}.{sig}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200{secure}"
                return self._json(200, {"ok": True}, {"Set-Cookie": cookie})
            return self._json(404, {"error": "Ruta no encontrada."})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception:
            return self._json(500, {"error": "No se pudo procesar la solicitud."})

    def log_message(self, fmt, *args):
        # Evita guardar IPs, correos o contenido de usuarios en logs HTTP.
        return


if __name__ == "__main__":
    initialize_db()
    LOOP_THREAD = threading.Thread(target=background_loop, name="paper-twap", daemon=True)
    LOOP_THREAD.start()
    threading.Thread(target=clock_lock_loop, name="lock-clock", daemon=True).start()
    threading.Thread(target=watchdog_loop, name="collector-watchdog", daemon=True).start()
    meta = pretrained_meta()
    if meta.get("sha256"):
        print(f"Modelo {meta.get('algorithmVersion') or 'preentrenado'} · SHA-256 {meta.get('sha256')}")
    print(f"5TC v{APP_VERSION} disponible en http://{HOST}:{PORT}")
    print("Base de métricas: " + str(DB_PATH))
    print("Colector y modelo en marcha dentro de este proceso. collect.py es opcional.")
    if ALLOW_ANY_HOST:
        print("AVISO: ALLOW_ANY_HOST está activo. No lo uses en un despliegue público.")
    if not ADMIN_PASSWORD:
        print("AVISO: ADMIN_PASSWORD no está configurada; el panel privado permanece bloqueado.")
    elif not admin_secret_ok():
        print("AVISO: ADMIN_SESSION_SECRET falta o tiene menos de 32 caracteres; el acceso privado queda desactivado.")
    if not SMTP_HOST:
        print("AVISO: SMTP_HOST no está configurado; comentarios se guardan pero no se envían por correo todavía.")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
