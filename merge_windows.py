#!/usr/bin/env python3
"""Merge another 5TC sqlite into this one. The same window id is kept once."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import server


def merge(source: Path) -> tuple[int, int]:
    if not source.exists():
        raise SystemExit("No está la base de origen: " + str(source))
    server.initialize_db()
    src = sqlite3.connect(source)
    src.row_factory = sqlite3.Row
    inserted = 0
    skipped = 0
    with server.database() as dest:
        rows = src.execute("SELECT * FROM window_log ORDER BY window_start").fetchall()
        columns = [row[1] for row in dest.execute("PRAGMA table_info(window_log)")]
        for row in rows:
            item = dict(row)
            start = int(item["window_start"])
            exists = dest.execute("SELECT missed FROM window_log WHERE window_start=?", (start,)).fetchone()
            if exists:
                # A live decision wins over a missed backfill of the same window.
                if int(exists["missed"] or 0) == 1 and int(item.get("missed") or 0) == 0:
                    dest.execute("DELETE FROM window_log WHERE window_start=? AND missed=1", (start,))
                else:
                    skipped += 1
                    continue
            use = [name for name in columns if name in item]
            dest.execute(
                f"INSERT INTO window_log({','.join(use)}) VALUES ({','.join('?' for _ in use)})",
                [item[name] for name in use],
            )
            inserted += 1
        ticks = src.execute("SELECT * FROM window_tick").fetchall()
        tick_cols = [row[1] for row in dest.execute("PRAGMA table_info(window_tick)")]
        for row in ticks:
            item = dict(row)
            use = [name for name in tick_cols if name in item]
            dest.execute(
                f"INSERT OR IGNORE INTO window_tick({','.join(use)}) VALUES ({','.join('?' for _ in use)})",
                [item[name] for name in use],
            )
    src.close()
    return inserted, skipped


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Uso: python3 merge_windows.py ruta/a/la/otra/5tc.sqlite3")
    inserted, skipped = merge(Path(sys.argv[1]))
    print(f"Ventanas nuevas: {inserted}. Ya estaban, sin duplicar: {skipped}.")
    server.sync_learner()


if __name__ == "__main__":
    main()
