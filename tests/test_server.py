import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["FIVETC_DB_PATH"] = str(Path(_TMP.name) / "test.sqlite3")
os.environ["ADMIN_PASSWORD"] = "test-secret"

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DB_PATH = Path(os.environ["FIVETC_DB_PATH"])
        server.ADMIN_PASSWORD = "test-secret"
        server.ADMIN_SECRET = "test-session-secret-32chars-minimum!!"
        server.SMTP_HOST = ""
        server.ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
        server.initialize_db()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)
        _TMP.cleanup()

    def request(self, method, path, payload=None, cookie=None, host=None, extra_headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload)
        if cookie:
            headers["Cookie"] = cookie
        if extra_headers:
            headers.update(extra_headers)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        data = r.read()
        result = json.loads(data) if r.getheader("Content-Type", "").startswith("application/json") else data
        headers_out = dict(r.getheaders())
        status = r.status
        c.close()
        return status, result, headers_out

    def test_health(self):
        status, data, _ = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["app"], "5TC")
        self.assertEqual(data["version"], "2.7.1")

    def test_visit_and_comment_persistence(self):
        status, _, _ = self.request("POST", "/api/visit", {"path": "/"})
        self.assertEqual(status, 202)
        status, result, _ = self.request("POST", "/api/comments", {
            "name": "QA", "email": "qa@example.com", "message": "Comentario de prueba automatizada 5TC"
        })
        self.assertEqual(status, 201)
        self.assertTrue(result["stored"])
        self.assertFalse(result["email_sent"])
        with server.database() as con:
            self.assertGreaterEqual(con.execute("SELECT COUNT(*) FROM comments").fetchone()[0], 1)
            self.assertGreaterEqual(con.execute("SELECT COUNT(*) FROM page_views").fetchone()[0], 1)

    def test_admin_private_metrics(self):
        self.request("POST", "/api/visit", {"path": "/"})
        self.request("POST", "/api/comments", {"message": "Comentario previo para comprobar métricas privadas"})
        status, _, headers = self.request("POST", "/api/admin/login", {"password": "test-secret"})
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        status, data, _ = self.request("GET", "/api/admin/stats", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["total_views"], 1)
        self.assertGreaterEqual(data["unique_total"], 1)
        self.assertGreaterEqual(data["unique_today"], 1)
        self.assertGreaterEqual(data["today_views"], 1)
        self.assertGreaterEqual(data["total_comments"], 1)
        status, _, _ = self.request("GET", "/api/admin/stats")
        self.assertEqual(status, 401)

    def test_comment_validation_and_honeypot(self):
        status, _, _ = self.request("POST", "/api/comments", {"message": "corto"})
        self.assertEqual(status, 400)
        status, result, _ = self.request("POST", "/api/comments", {"message": "bot spam message valid length", "website": "filled"})
        self.assertEqual(status, 202)
        self.assertFalse(result["email_sent"])

    def test_env_loader_does_not_override_existing(self):
        path = Path(_TMP.name) / "sample.env"
        path.write_text("FIVETC_ENV_TEST_KEEP=fromfile\nFIVETC_ENV_TEST_NEW=loaded\n# comment\n", encoding="utf-8")
        os.environ["FIVETC_ENV_TEST_KEEP"] = "existing"
        os.environ.pop("FIVETC_ENV_TEST_NEW", None)
        try:
            server.load_env_file(path)
            self.assertEqual(os.environ["FIVETC_ENV_TEST_KEEP"], "existing")
            self.assertEqual(os.environ["FIVETC_ENV_TEST_NEW"], "loaded")
        finally:
            os.environ.pop("FIVETC_ENV_TEST_KEEP", None)
            os.environ.pop("FIVETC_ENV_TEST_NEW", None)

    def test_news_route_does_not_wait_on_gdelt(self):
        started = time.time()
        status, data, _ = self.request("GET", "/api/news")
        self.assertEqual(status, 200)
        self.assertLess(time.time() - started, 1.5)
        self.assertIn("articles", data)

    def test_polymarket_slug_validation(self):
        with self.assertRaises(ValueError):
            server.polymarket_event("not-a-btc-market")


    def test_polymarket_v2_uses_position_ids(self):
        original_http = server.http_json
        original_quote = server.clob_quote
        seen = []
        try:
            server.http_json = lambda url, timeout=8: [{
                "slug": "btc-updown-5m-1700000100",
                "markets": [{
                    "version": "v2",
                    "outcomes": '["Up","Down"]',
                    "positionIds": '["V2_UP","V2_DOWN"]',
                    "clobTokenIds": '["LEGACY_UP","LEGACY_DOWN"]',
                    "question": "BTC Up or Down",
                    "acceptingOrders": True
                }]
            }]
            server.clob_quote = lambda token: (seen.append(token) or {"bid": 0.49, "bidSize": 4, "ask": 0.51, "askSize": 5})
            server.CACHE.pop("polymarket:btc-updown-5m-1700000100", None)
            data = server.polymarket_event("btc-updown-5m-1700000100")
            self.assertEqual(seen, ["V2_UP", "V2_DOWN"])
            self.assertEqual(data["version"], "v2")
        finally:
            server.http_json = original_http
            server.clob_quote = original_quote
            server.CACHE.pop("polymarket:btc-updown-5m-1700000100", None)

    def test_polymarket_v1_ignores_position_ids_when_version_is_v1(self):
        original_http = server.http_json
        original_quote = server.clob_quote
        seen = []
        try:
            server.http_json = lambda url, timeout=8: [{
                "slug": "btc-updown-5m-1700000400",
                "markets": [{
                    "version": "v1",
                    "outcomes": '["Up","Down"]',
                    "positionIds": ["V2_UP", "V2_DOWN"],
                    "clobTokenIds": '["LEGACY_UP","LEGACY_DOWN"]',
                    "question": "BTC Up or Down",
                    "acceptingOrders": True
                }]
            }]
            server.clob_quote = lambda token: (seen.append(token) or {"bid": 0.49, "bidSize": 4, "ask": 0.51, "askSize": 5})
            server.CACHE.pop("polymarket:btc-updown-5m-1700000400", None)
            data = server.polymarket_event("btc-updown-5m-1700000400")
            self.assertEqual(seen, ["LEGACY_UP", "LEGACY_DOWN"])
            self.assertEqual(data["version"], "v1")
        finally:
            server.http_json = original_http
            server.clob_quote = original_quote
            server.CACHE.pop("polymarket:btc-updown-5m-1700000400", None)

    def test_comment_limit_ignores_user_agent(self):
        server.COMMENT_ATTEMPTS.clear()
        for i in range(4):
            status, _, _ = self.request("POST", "/api/comments", {"message": "Comentario de abuso numero %s xx" % i})
            self.assertEqual(status, 201)
        # El helper no cambia User-Agent; el límite es por IP. Un quinto debe fallar.
        status, data, _ = self.request("POST", "/api/comments", {"message": "Comentario de abuso numero final"})
        self.assertEqual(status, 429)
        server.COMMENT_ATTEMPTS.clear()

    def test_twap_probability_extremes(self):
        self.assertLess(server.prob_up(90, 100, 2, 15), 0.02)
        self.assertAlmostEqual(server.fee_cost(0.50), 0.51)
        status, data, _ = self.request("GET", "/api/paper")
        self.assertEqual(status, 200)
        self.assertFalse(data["calibrated"])
        self.assertIn("windows", data)

    def test_milestone_payload_and_backoff(self):
        self.assertEqual(server.milestone_backoff_seconds(0), 60)
        self.assertEqual(server.milestone_backoff_seconds(3), 480)
        self.assertEqual(server.milestone_backoff_seconds(20), 3600)
        payload = server.milestone_payload({
            "resolved": 1000,
            "hitRate": 0.51,
            "brier": 0.25,
            "calibration": [],
            "paperPnlPerShare": 0.01,
            "firstWindowAt": "2026-12-31T03:05:00+00:00",
            "lastWindowAt": "2026-12-31T10:00:00+00:00",
        }, 1000)
        self.assertEqual(payload["milestone"], 1000)
        self.assertEqual(payload["app"], "btc-five-desk")
        self.assertEqual(payload["resolved"], 1000)
        self.assertIn("hit_rate", payload)
        self.assertIn("pnl_after_fees", payload)

    def test_milestone_notify_skips_without_secret_or_count(self):
        old = os.environ.get("MILESTONE_WEBHOOK_SECRET")
        os.environ.pop("MILESTONE_WEBHOOK_SECRET", None)
        try:
            server.notify_milestones()
            with server.database() as con:
                rows = con.execute("SELECT milestone FROM paper_milestones").fetchall()
            self.assertEqual(rows, [])
        finally:
            if old is None:
                os.environ.pop("MILESTONE_WEBHOOK_SECRET", None)
            else:
                os.environ["MILESTONE_WEBHOOK_SECRET"] = old

    def test_milestone_notify_requires_explicit_https_url(self):
        self.assertFalse(hasattr(server, "DEFAULT_WEBHOOK_URL"))
        old_secret = os.environ.get("MILESTONE_WEBHOOK_SECRET")
        old_url = os.environ.get("MILESTONE_WEBHOOK_URL")
        calls = []
        original = server.urllib.request.urlopen

        def guard(*_args, **_kwargs):
            calls.append(True)
            raise AssertionError("no se debe enviar un aviso de prueba")

        server.urllib.request.urlopen = guard
        try:
            os.environ["MILESTONE_WEBHOOK_SECRET"] = "test-secret-not-for-network"
            os.environ.pop("MILESTONE_WEBHOOK_URL", None)
            server.MILESTONE_SKIP_LOGGED = False
            server.notify_milestones()
            os.environ["MILESTONE_WEBHOOK_URL"] = "http://example.invalid/hook"
            self.assertEqual(server.milestone_webhook_url(), "")
            server.notify_milestones()
            self.assertEqual(calls, [])
            with server.database() as con:
                rows = con.execute("SELECT milestone FROM paper_milestones").fetchall()
            self.assertEqual(rows, [])
        finally:
            server.urllib.request.urlopen = original
            if old_secret is None:
                os.environ.pop("MILESTONE_WEBHOOK_SECRET", None)
            else:
                os.environ["MILESTONE_WEBHOOK_SECRET"] = old_secret
            if old_url is None:
                os.environ.pop("MILESTONE_WEBHOOK_URL", None)
            else:
                os.environ["MILESTONE_WEBHOOK_URL"] = old_url

    def test_cron_paper_requires_secret(self):
        old = os.environ.get("CRON_SECRET")
        try:
            os.environ.pop("CRON_SECRET", None)
            status, data, _ = self.request("GET", "/api/cron/paper")
            self.assertEqual(status, 503)
            os.environ["CRON_SECRET"] = "cron-secret-for-tests"
            status, data, _ = self.request("GET", "/api/cron/paper")
            self.assertEqual(status, 401)
            status, data, _ = self.request("GET", "/api/cron/paper", extra_headers={"Authorization": "Bearer wrong"})
            self.assertEqual(status, 401)
            status, data, _ = self.request("GET", "/api/cron/paper", extra_headers={"Authorization": "Bearer cron-secret-for-tests"})
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
        finally:
            if old is None:
                os.environ.pop("CRON_SECRET", None)
            else:
                os.environ["CRON_SECRET"] = old

    def test_paper_stats_requires_token(self):
        old = server.PAPER_STATS_TOKEN
        try:
            server.PAPER_STATS_TOKEN = ""
            status, data, _ = self.request("GET", "/api/paper/stats")
            self.assertEqual(status, 503)
            server.PAPER_STATS_TOKEN = "stats-token-for-tests"
            status, data, _ = self.request("GET", "/api/paper/stats")
            self.assertEqual(status, 401)
            status, data, _ = self.request("GET", "/api/paper/stats", extra_headers={"X-Paper-Stats-Token": "wrong"})
            self.assertEqual(status, 401)
            status, data, _ = self.request(
                "GET", "/api/paper/stats", extra_headers={"X-Paper-Stats-Token": "stats-token-for-tests"}
            )
            self.assertEqual(status, 200)
            for key in ("resolved", "hitRate", "brier", "calibration", "paperPnlPerShare", "firstWindow", "lastWindow"):
                self.assertIn(key, data)
        finally:
            server.PAPER_STATS_TOKEN = old

    def test_unsorted_clob_book(self):
        quote = server.quote_from_book({
            "bids": [{"price": "0.42", "size": "10"}, {"price": "0.47", "size": "5"}, {"price": "0"}],
            "asks": [{"price": "0.55", "size": "3"}, {"price": "0.51", "size": "8"}],
        })
        self.assertEqual(quote["bid"], 0.47)
        self.assertEqual(quote["bidSize"], 5.0)
        self.assertEqual(quote["ask"], 0.51)
        self.assertEqual(quote["askSize"], 8.0)

    def test_password_length_does_not_500(self):
        status, _, _ = self.request("POST", "/api/admin/login", {"password": "x"})
        self.assertEqual(status, 401)
        status, _, _ = self.request("POST", "/api/admin/login", {"password": "test-secret-but-much-longer-than-the-real-one"})
        self.assertEqual(status, 401)

    def test_admin_login_rate_limit(self):
        server.LOGIN_ATTEMPTS.clear()
        for _ in range(server.LOGIN_MAX_ATTEMPTS):
            status, _, _ = self.request("POST", "/api/admin/login", {"password": "wrong"})
            self.assertEqual(status, 401)
        status, data, _ = self.request("POST", "/api/admin/login", {"password": "test-secret"})
        self.assertEqual(status, 429)
        self.assertIn("bloqueado", data["error"].lower())
        server.LOGIN_ATTEMPTS.clear()

    def test_example_admin_password_rejected(self):
        old = server.ADMIN_PASSWORD
        try:
            server.ADMIN_PASSWORD = "CAMBIA_ESTA_CONTRASENA_LARGA"
            status, _, _ = self.request("POST", "/api/admin/login", {"password": "CAMBIA_ESTA_CONTRASENA_LARGA"})
            self.assertEqual(status, 503)
        finally:
            server.ADMIN_PASSWORD = old

    def test_admin_secret_required(self):
        old = server.ADMIN_SECRET
        try:
            server.ADMIN_SECRET = "short"
            status, _, _ = self.request("POST", "/api/admin/login", {"password": "test-secret"})
            self.assertEqual(status, 503)
            server.ADMIN_SECRET = ""
            status, _, _ = self.request("POST", "/api/admin/login", {"password": "test-secret"})
            self.assertEqual(status, 503)
        finally:
            server.ADMIN_SECRET = old

    def test_unknown_host_rejected(self):
        status, _, _ = self.request("GET", "/api/health", host="evil.example")
        self.assertEqual(status, 403)

    def test_cache_skips_errors_and_keeps_stale(self):
        key = "unit:err"
        server.CACHE.pop(key, None)

        def explode():
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            server.cached(key, 30, explode, stale_ttl=0)
        self.assertNotIn(key, server.CACHE)
        fresh_key = "unit:ok"
        server.CACHE.pop(fresh_key, None)
        calls = {"n": 0}

        def ok():
            calls["n"] += 1
            return {"n": calls["n"]}

        self.assertEqual(server.cached(fresh_key, 30, ok)["n"], 1)
        self.assertEqual(server.cached(fresh_key, 30, ok)["n"], 1)
        stale_key = "unit:stale"
        server.CACHE[stale_key] = (time.time() - 10, {"v": 7})

        def down():
            raise RuntimeError("down")

        got = server.cached(stale_key, 1, down, stale_ttl=30)
        self.assertEqual(got["v"], 7)
        self.assertTrue(got["stale"])

    def test_fee_schedule_parse(self):
        parsed = server._fee_schedule({"exponent": 1, "rate": 0.05, "takerOnly": True, "rebateRate": 0.2})
        self.assertEqual(parsed["rate"], 0.05)
        self.assertEqual(parsed["exponent"], 1.0)
        self.assertTrue(parsed["takerOnly"])
        self.assertIsNone(server._fee_schedule("not-json{"))

    def test_comment_attempt_prune(self):
        now = time.time()
        server.COMMENT_ATTEMPTS["old-fingerprint"] = [now - 5000]
        server.prune_comment_attempts(now)
        self.assertNotIn("old-fingerprint", server.COMMENT_ATTEMPTS)

    def test_paper_history_keeps_prices_and_scores_public_decisions(self):
        start = 1_700_000_000
        with server.database() as con:
            con.execute("DELETE FROM window_postmortem WHERE window_start IN (?, ?)", (start, start + 300))
            con.execute("DELETE FROM window_log WHERE window_start IN (?, ?)", (start, start + 300))
            con.execute(
                """INSERT INTO window_log(
                    window_start, recorded_at, strike, strike_source, spot, p_up, decision, outcome,
                    price_to_beat, live_price, final_price, locked, confidence
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (start, "2027-01-02T04:13:01+00:00", 47137.60, "polymarket", 47120.10, None, "DOWN", "DOWN",
                 47137.60, 47120.10, 47091.33, 1, 0.57),
            )
            con.execute(
                """INSERT INTO window_log(
                    window_start, recorded_at, strike, strike_source, spot, decision, outcome,
                    price_to_beat, live_price, final_price, locked, confidence
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (start + 300, "2027-01-02T04:18:01+00:00", 47091.33, "polymarket", None, "UP", "UP",
                 None, None, None, 1, 0.62),
            )
            con.execute(
                "INSERT INTO window_tick(window_start, elapsed, captured_at, live_price, price_to_beat) VALUES (?,?,?,?,?)",
                (start + 300, 180, "2027-01-02T04:18:01+00:00", 47100.25, 47091.33),
            )
            for window in (start, start + 300):
                con.execute(
                    "INSERT INTO window_postmortem(window_start, created_at, verdict, why, payload) VALUES (?,?,?,?,?)",
                    (window, "2027-01-02T04:20:00+00:00", "acierto", "La lectura pública coincidió.", "{}"),
                )
        server.fill_missing_window_prices(start + 300, 47108.39, 47091.33)
        status, data, _ = self.request("GET", "/api/paper")
        self.assertEqual(status, 200)
        history = {row["windowStart"]: row for row in data["board"]["history"]}
        self.assertAlmostEqual(history[start]["priceToBeat"], 47137.60)
        self.assertAlmostEqual(history[start]["livePrice"], 47120.10)
        self.assertAlmostEqual(history[start]["finalPrice"], 47091.33)
        self.assertAlmostEqual(history[start + 300]["priceToBeat"], 47091.33)
        self.assertAlmostEqual(history[start + 300]["livePrice"], 47100.25)
        self.assertAlmostEqual(history[start + 300]["finalPrice"], 47108.39)
        decided = [row for row in server.paper_rows() if row["decision"] in ("UP", "DOWN") and row["outcome"] in ("UP", "DOWN")]
        hits = sum(1 for row in decided if row["decision"] == row["outcome"])
        self.assertGreaterEqual(data["directionN"], 2)
        self.assertGreaterEqual(data["directionHits"], 2)
        self.assertEqual(data["directionHits"], sum(
            1 for row in server.paper_rows()
            if row["outcome"] and row["decision"] in ("UP", "DOWN") and row["decision"] == row["outcome"]
        ))
        self.assertEqual(data["directionN"], len([
            row for row in server.paper_rows()
            if row["outcome"] and row["decision"] in ("UP", "DOWN")
        ]))
        self.assertEqual(hits, sum(1 for row in decided if row["decision"] == row["outcome"]))
        self.assertEqual(data["windowsBase"], 8589)
        self.assertEqual(data["windowsSince"], server.windows_since_base())
        self.assertEqual(data["windowsTotal"], 8589 + data["windowsSince"])
        before = data["windowsTotal"]
        closed = 1_798_819_500
        opened = 1_798_819_800
        with server.database() as con:
            con.execute("DELETE FROM window_log WHERE window_start IN (?, ?)", (closed, opened))
            con.execute(
                """INSERT INTO window_log(
                    window_start, recorded_at, strike, strike_source, decision, outcome, locked
                ) VALUES (?,?,?,?,?,?,?)""",
                (closed, "2027-01-02T10:00:00+00:00", 47000, "polymarket", "UP", "UP", 1),
            )
            con.execute(
                """INSERT INTO window_log(
                    window_start, recorded_at, strike, strike_source, decision, locked
                ) VALUES (?,?,?,?,?,?)""",
                (opened, "2027-01-02T10:05:00+00:00", 47000, "polymarket", "DOWN", 1),
            )
        status, again, _ = self.request("GET", "/api/paper")
        self.assertEqual(status, 200)
        self.assertEqual(again["windowsTotal"], before + 1)
        self.assertGreater(again["recorded"], data["recorded"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
