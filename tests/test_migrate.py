import sqlite3
import tempfile
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class MigrateTests(unittest.TestCase):
    def test_v108_sqlite_keeps_rows_and_adds_shadow(self):
        tmp = tempfile.TemporaryDirectory()
        path = Path(tmp.name) / "legacy.sqlite3"
        con = sqlite3.connect(path)
        con.execute("""CREATE TABLE window_log (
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
            resolution_source TEXT,
            bid_up REAL,
            bid_down REAL,
            price_to_beat REAL,
            final_price REAL,
            spread_up REAL,
            locked INTEGER NOT NULL DEFAULT 0,
            decision_elapsed REAL,
            confidence REAL,
            live_price REAL,
            features TEXT
        )""")
        con.execute("""CREATE TABLE window_tick (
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
            PRIMARY KEY (window_start, elapsed)
        )""")
        con.execute("""CREATE TABLE model_forecast (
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
        con.execute(
            """INSERT INTO window_log(
                window_start, recorded_at, strike, strike_source, spot, p_up, ask_up, ask_down,
                candidate, decision, outcome, locked, price_to_beat, live_price
            ) VALUES (1700000000, '2026-12-31T00:01:30+00:00', 100, 'polymarket', 101, 0.92, 0.40, 0.62,
                      'ABSTENERSE', 'ABSTENERSE', 'UP', 1, 100, 101)"""
        )
        con.execute(
            """INSERT INTO model_forecast(
                window_start, predicted_at, p_learned, p_market, features, ask_up, ask_down, outcome, learned_at
            ) VALUES (1700000000, '2026-12-31T00:01:30+00:00', 0.92, 0.55, '[0,0,0,0]', 0.40, 0.62, 'UP', '2026-12-31T00:05:00+00:00')"""
        )
        con.execute(
            """INSERT INTO window_tick(
                window_start, elapsed, captured_at, live_price, price_to_beat, p_up, p_market, ask_up, ask_down, side
            ) VALUES (1700000000, 90, '2026-12-31T00:01:30+00:00', 101, 100, 0.92, 0.55, 0.40, 0.62, 'ABSTENERSE')"""
        )
        con.commit()
        con.close()

        previous = server.DB_PATH
        try:
            server.DB_PATH = path
            server.initialize_db()
            with server.database() as migrated:
                row = migrated.execute("SELECT decision, outcome, shadow_side, live_price FROM window_log WHERE window_start=1700000000").fetchone()
                tick = migrated.execute("SELECT side, shadow_side, p_up FROM window_tick WHERE window_start=1700000000").fetchone()
                count = migrated.execute("SELECT COUNT(*) FROM window_log").fetchone()[0]
        finally:
            server.DB_PATH = previous
            tmp.cleanup()

        self.assertEqual(count, 1)
        self.assertEqual(row["decision"], "ABSTENERSE")
        self.assertEqual(row["outcome"], "UP")
        self.assertEqual(row["live_price"], 101)
        self.assertEqual(row["shadow_side"], "UP")
        self.assertEqual(tick["side"], "ABSTENERSE")
        self.assertEqual(tick["shadow_side"], "UP")
        self.assertEqual(tick["p_up"], 0.92)

    def test_ticks_keep_recording_after_the_lock(self):
        source = Path(__file__).resolve().parents[1].joinpath("server.py").read_text(encoding="utf-8")
        desk = Path(__file__).resolve().parents[1].joinpath("lib/desk.mjs").read_text(encoding="utf-8")
        self.assertIn("if elapsed <= decide.DEADLINE_S and barrier.get(\"livePrice\") is not None:", source)
        self.assertNotIn("if not already_locked and elapsed <= decide.DEADLINE_S", source)
        self.assertIn("if (elapsed <= DEADLINE_S && barrier.livePrice != null)", desk)
        self.assertNotIn("if (!already && elapsed <= DEADLINE_S && barrier.livePrice != null)", desk)


if __name__ == "__main__":
    unittest.main(verbosity=2)
