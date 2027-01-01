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
    server.write_paper_csv()


def main() -> None:
    server.initialize_db()
    server.sync_learner()
    print("5TC collector. Ctrl+C para parar.")
    print("Base: " + str(server.DB_PATH))
    print("CSV: " + str(server.DATA_DIR / "5tc-paper.csv"))
    last = None
    last_beat = time.time()
    while True:
        started = time.time()
        try:
            server.refresh_twap_samples()
            if server.claim_collector_lease():
                server.record_paper_window()
                filled = server.backfill_missed_windows()
                server.sync_learner()
                write_csv()
                if filled:
                    print(f"ventanas perdidas rellenadas sin decisión: {filled}", flush=True)
            now = snapshot()
            if now != last:
                print(
                    time.strftime("%H:%M:%S", time.gmtime())
                    + f" UTC · grabadas {now[0]} · resueltas {now[1]} · aprendidas {now[2]} · modelo {now[3] or '—'}",
                    flush=True,
                )
                last = now
            last_beat = time.time()
            if time.time() - started > 12:
                print(f"collector: ciclo lento {time.time() - started:.1f}s", flush=True)
        except Exception as error:
            print("collector: " + str(error)[:180], flush=True)
        if time.time() - last_beat > 45:
            print("collector watchdog: sin ciclo completo; se reintenta", flush=True)
            last_beat = time.time()
        time.sleep(2)


if __name__ == "__main__":
    main()
