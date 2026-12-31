#!/usr/bin/env python3
"""Record and resolve every BTC 5-minute window without a browser.

Writes data/5tc.sqlite3 and data/5tc-paper.csv, and updates the learned model
after each newly resolved window.
"""
from __future__ import annotations

import time

import server


def snapshot() -> tuple[int, int, int, str | None]:
    with server.database() as con:
        recorded = con.execute("SELECT COUNT(*) FROM window_log").fetchone()[0]
        resolved = con.execute("SELECT COUNT(*) FROM window_log WHERE outcome IS NOT NULL").fetchone()[0]
        learned = con.execute("SELECT COUNT(*) FROM model_forecast WHERE learned_at IS NOT NULL").fetchone()[0]
        state = con.execute("SELECT updated_at FROM model_state WHERE id=1").fetchone()
    return recorded, resolved, learned, None if not state else state[0]


def write_csv() -> None:
    path = server.DATA_DIR / "5tc-paper.csv"
    path.write_text(server.paper_csv(), encoding="utf-8")


def main() -> None:
    server.initialize_db()
    server.sync_learner()
    print("5TC collector. Ctrl+C para parar.")
    print("Base: " + str(server.DB_PATH))
    print("CSV: " + str(server.DATA_DIR / "5tc-paper.csv"))
    last = None
    while True:
        try:
            server.refresh_twap_samples()
            server.record_paper_window()
            server.sync_learner()
            write_csv()
            now = snapshot()
            if now != last:
                print(
                    time.strftime("%H:%M:%S", time.gmtime())
                    + f" UTC · grabadas {now[0]} · resueltas {now[1]} · aprendidas {now[2]} · modelo {now[3] or '—'}",
                    flush=True,
                )
                last = now
        except Exception as error:
            print("collector: " + str(error)[:180], flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main()
