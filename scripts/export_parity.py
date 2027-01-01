#!/usr/bin/env python3
"""Write recorded windows and the Python decisions Dart must match."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import decide
import learn

CACHE = Path("/agent/repos/tmp-2b2b9a5c7d80c369/data/backfill-cache/reconstructed.jsonl")
OUT = ROOT / "brain" / "test" / "parity_windows.json"


def main() -> None:
    model = json.loads((ROOT / "model" / "pretrained.json").read_text(encoding="utf-8"))
    weights = [float(x) for x in model["weights"]]
    seen = int(model["windowsLearned"])
    rows = []
    with CACHE.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("source") != "polymarket-twap60":
                continue
            snap = (row.get("locks") or {}).get("180") or {}
            if not snap.get("verified") or snap.get("features") is None or snap.get("market") is None:
                continue
            fill = snap.get("fillUp")
            if fill is None or not (0.05 <= float(fill) <= 0.95):
                continue
            rows.append((row, snap))
    picked = rows[-40:]
    out = []
    for row, snap in picked:
        feats = [float(x) for x in snap["features"]]
        market = float(snap["market"])
        p = learn.predict(weights, feats, market, seen)
        ask_up = snap.get("fillUp")
        ask_down = None if ask_up is None else max(0.0, min(1.0, 1 - float(snap.get("market") or ask_up)))
        shadow = learn.side_if_edge(p, None if ask_up is None else float(ask_up), None if ask_down is None else float(ask_down), seen) or "WAIT"
        out.append({
            "windowStart": row["window_start"],
            "features": feats,
            "market": market,
            "seen": seen,
            "weights": weights,
            "pLearned": p,
            "shadow": shadow,
            "direction": "UP" if p >= 0.5 else "DOWN",
            "askUp": None if ask_up is None else float(ask_up),
            "askDown": None if ask_down is None else float(ask_down),
            "shouldLock179": decide.should_lock(179, 180, True),
            "shouldLock180": decide.should_lock(180, 180, True),
            "readingAtClose": "WAIT",
        })
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out) + "\n", encoding="utf-8")
    print(f"parity windows {len(out)}")


if __name__ == "__main__":
    main()
