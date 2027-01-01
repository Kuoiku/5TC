import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["FIVETC_DB_PATH"] = str(Path(_TMP.name) / "reliability.sqlite3")

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import merge_windows
import server


class HangHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        time.sleep(8)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, fmt, *args):
        return


class ReliabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DB_PATH = Path(_TMP.name) / "reliability.sqlite3"
        server.initialize_db()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), HangHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        _TMP.cleanup()

    def test_hung_request_returns_before_the_socket_would(self):
        started = time.time()
        with self.assertRaises(Exception):
            server._http_json_once(f"http://127.0.0.1:{self.port}/hang", 1)
        self.assertLess(time.time() - started, 3)

    def test_missed_window_stays_out_of_the_live_log(self):
        with server.database() as con:
            con.execute(
                """INSERT OR REPLACE INTO window_log(
                    window_start, recorded_at, strike, strike_source, decision, outcome, locked, missed, shadow_side
                ) VALUES (1500, '2027-01-01T00:00:00+00:00', 100, 'gamma-backfill', 'ABSTENERSE', 'UP', 1, 1, 'ABSTENERSE')"""
            )
            con.execute(
                """INSERT OR REPLACE INTO window_log(
                    window_start, recorded_at, strike, strike_source, decision, outcome, locked, missed, p_up
                ) VALUES (1800, '2027-01-01T00:05:00+00:00', 100, 'polymarket', 'ABSTENERSE', 'DOWN', 1, 0, 0.4)"""
            )
        rows = server.paper_rows()
        starts = {int(row["window_start"]) for row in rows}
        self.assertIn(1800, starts)
        self.assertNotIn(1500, starts)
        summary = server.paper_summary()
        self.assertEqual(summary["recorded"], len(rows))

    def test_merge_keeps_one_row_per_window(self):
        other = Path(_TMP.name) / "other.sqlite3"
        src = sqlite3.connect(other)
        src.execute("""CREATE TABLE window_log (
            window_start INTEGER PRIMARY KEY,
            recorded_at TEXT NOT NULL,
            strike REAL,
            strike_source TEXT NOT NULL,
            decision TEXT NOT NULL,
            outcome TEXT,
            locked INTEGER,
            missed INTEGER
        )""")
        src.execute("""CREATE TABLE window_tick (
            window_start INTEGER NOT NULL,
            elapsed REAL NOT NULL,
            captured_at TEXT NOT NULL,
            PRIMARY KEY (window_start, elapsed)
        )""")
        src.execute(
            "INSERT INTO window_log VALUES (9000, '2027-01-01T00:05:00+00:00', 100, 'polymarket', 'UP', 'DOWN', 1, 0)"
        )
        src.execute(
            "INSERT INTO window_log VALUES (9300, '2027-01-01T00:10:00+00:00', 100, 'polymarket', 'ABSTENERSE', 'UP', 1, 0)"
        )
        src.commit()
        src.close()
        with server.database() as con:
            con.execute(
                """INSERT OR REPLACE INTO window_log(
                    window_start, recorded_at, strike, strike_source, decision, outcome, locked, missed
                ) VALUES (9000, '2027-01-01T00:05:00+00:00', 100, 'polymarket', 'ABSTENERSE', 'DOWN', 1, 0)"""
            )
        inserted, skipped = merge_windows.merge(other)
        self.assertEqual(inserted, 1)
        self.assertEqual(skipped, 1)
        again = merge_windows.merge(other)
        self.assertEqual(again, (0, 2))
        with server.database() as con:
            n = con.execute("SELECT COUNT(*) FROM window_log WHERE window_start IN (9000, 9300)").fetchone()[0]
            decision = con.execute("SELECT decision FROM window_log WHERE window_start=9000").fetchone()[0]
        self.assertEqual(n, 2)
        self.assertEqual(decision, "ABSTENERSE")

    def test_pretrained_file_shape_when_present(self):
        path = Path(__file__).resolve().parents[1] / "model" / "pretrained.json"
        if not path.exists():
            self.skipTest("pretrained todavía no generado")
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(payload["weights"]), 4)
        self.assertGreaterEqual(payload["windowsLearned"], 3000)
