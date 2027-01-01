import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["FIVETC_DB_PATH"] = str(Path(_TMP.name) / "restore.sqlite3")

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import merge_windows
import server


class RestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DB_PATH = Path(_TMP.name) / "restore.sqlite3"
        server.initialize_db()

    @classmethod
    def tearDownClass(cls):
        _TMP.cleanup()

    def test_backup_merge_keeps_every_window_once(self):
        with server.database() as con:
            for start, decision in ((3000, "UP"), (3300, "DOWN"), (3600, "ABSTENERSE")):
                con.execute(
                    """INSERT OR REPLACE INTO window_log(
                        window_start, recorded_at, strike, strike_source, decision, outcome, locked, missed
                    ) VALUES (?, '2027-01-01T00:00:00+00:00', 100, 'polymarket', ?, 'UP', 1, 0)""",
                    (start, decision),
                )
        backup = Path(_TMP.name) / "lenovo-backup.sqlite3"
        source = sqlite3.connect(server.DB_PATH)
        dest = sqlite3.connect(backup)
        source.backup(dest)
        source.close()
        dest.close()

        restored = Path(_TMP.name) / "restored.sqlite3"
        server.DB_PATH = restored
        server.initialize_db()
        inserted, skipped = merge_windows.merge(backup)
        self.assertEqual(inserted, 3)
        self.assertEqual(skipped, 0)
        again = merge_windows.merge(backup)
        self.assertEqual(again, (0, 3))
        with server.database() as con:
            rows = con.execute("SELECT window_start, decision FROM window_log ORDER BY window_start").fetchall()
        self.assertEqual([int(row["window_start"]) for row in rows], [3000, 3300, 3600])
        self.assertEqual([row["decision"] for row in rows], ["UP", "DOWN", "ABSTENERSE"])
        server.DB_PATH = Path(_TMP.name) / "restore.sqlite3"
