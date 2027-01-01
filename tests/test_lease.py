import os
import tempfile
import time
import unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["FIVETC_DB_PATH"] = str(Path(_TMP.name) / "lease.sqlite3")

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server


class LeaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.DB_PATH = Path(_TMP.name) / "lease.sqlite3"
        server.initialize_db()

    def test_second_owner_waits_until_the_lease_expires(self):
        server.COLLECTOR_OWNER = "owner-a"
        self.assertTrue(server.claim_collector_lease())
        server.COLLECTOR_OWNER = "owner-b"
        self.assertFalse(server.claim_collector_lease())
        with server.database() as con:
            con.execute(
                "UPDATE collector_lease SET heartbeat_at=? WHERE id=1",
                (time.time() - server.COLLECTOR_LEASE_S - 1,),
            )
        self.assertTrue(server.claim_collector_lease())
        with server.database() as con:
            row = con.execute("SELECT owner FROM collector_lease WHERE id=1").fetchone()
            windows = con.execute("SELECT COUNT(*) FROM window_log").fetchone()[0]
        self.assertEqual(row["owner"], "owner-b")
        self.assertEqual(windows, 0)

    def test_server_start_runs_the_collector_loop(self):
        source = Path(__file__).resolve().parents[1].joinpath("server.py").read_text(encoding="utf-8")
        self.assertIn("threading.Thread(target=background_loop", source)
        self.assertIn("write_paper_csv()", source)
        readme = Path(__file__).resolve().parents[1].joinpath("README.md").read_text(encoding="utf-8")
        self.assertIn("collect.py` es opcional", readme)
        self.assertNotIn("Para seguir grabando ventanas aunque cierres el navegador", readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
