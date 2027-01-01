#!/usr/bin/env python3
"""Retrain the residual model on TWAP-verified windows only, lock at 180 s."""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import learn

CACHE = Path(os.environ.get("FIVETC_BACKFILL", "/agent/repos/tmp-2b2b9a5c7d80c369/data/backfill-cache/reconstructed.jsonl"))
LOCK = 180
FEE = learn.HEADLINE_FEE


def digest(payload: dict) -> str:
    body = {key: payload[key] for key in payload if key != "sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def load_rows() -> list[dict]:
    rows = []
    with CACHE.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row.get("source") != "polymarket-twap60":
                continue
            if row.get("outcome") not in ("UP", "DOWN"):
                continue
            snap = (row.get("locks") or {}).get(str(LOCK)) or {}
            if not snap.get("verified") or snap.get("features") is None or snap.get("market") is None:
                continue
            rows.append(row)
    rows.sort(key=lambda row: int(row["window_start"]))
    return rows


def fill_pnl(side: str, outcome: str, fill_up: float | None) -> float | None:
    if side not in ("UP", "DOWN") or fill_up is None:
        return None
    fill = fill_up if side == "UP" else 1.0 - fill_up
    if fill < 0.05 or fill > 0.95:
        return None
    cost = fill + FEE
    return (1.0 - cost) if side == outcome else -cost


def walk(rows: list[dict], weights: list[float] | None = None, seen: int = 0) -> tuple[list[dict], list[float], int]:
    weights = list(weights) if weights is not None else learn.blank_weights()
    out = []
    for row in rows:
        snap = row["locks"][str(LOCK)]
        p = learn.predict(weights, snap["features"], snap["market"], seen)
        item = {
            "window_start": row["window_start"],
            "outcome": row["outcome"],
            "p": p,
            "market": snap["market"],
            "fill": snap.get("fillUp"),
            "seen": seen,
        }
        out.append(item)
        weights = learn.update(weights, snap["features"], snap["market"], 1.0 if row["outcome"] == "UP" else 0.0, seen)
        seen += 1
    return out, weights, seen


def summarize(items: list[dict]) -> dict:
    hits = 0
    market_hits = 0
    pnls = []
    market_pnls = []
    brier = 0.0
    market_brier = 0.0
    for item in items:
        up = item["outcome"] == "UP"
        hits += int((item["p"] >= 0.5) == up)
        market_hits += int((item["market"] >= 0.5) == up)
        brier += (item["p"] - (1.0 if up else 0.0)) ** 2
        market_brier += (item["market"] - (1.0 if up else 0.0)) ** 2
        side = "UP" if item["p"] >= 0.5 else "DOWN"
        pnl = fill_pnl(side, item["outcome"], item["fill"])
        if pnl is not None:
            pnls.append(pnl)
        mside = "UP" if item["market"] >= 0.5 else "DOWN"
        mp = fill_pnl(mside, item["outcome"], item["fill"])
        if mp is not None:
            market_pnls.append(mp)
    n = len(items)
    mean = sum(pnls) / len(pnls) if pnls else None
    return {
        "n": n,
        "hitRate": hits / n if n else None,
        "marketHitRate": market_hits / n if n else None,
        "brier": brier / n if n else None,
        "marketBrier": market_brier / n if n else None,
        "pnlN": len(pnls),
        "pnlMean": mean,
        "marketPnlMean": (sum(market_pnls) / len(market_pnls)) if market_pnls else None,
        "sameSide": sum(1 for item in items if (item["p"] >= 0.5) == (item["market"] >= 0.5)) / n if n else None,
    }


def block_bootstrap(items: list[dict], draws: int = 800) -> dict:
    if not items:
        return {"hitLow": None, "hitHigh": None, "pnlLow": None, "pnlHigh": None}
    days: dict[int, list[dict]] = {}
    for item in items:
        day = int(item["window_start"]) // 86400
        days.setdefault(day, []).append(item)
    keys = sorted(days)
    rng = random.Random(11)
    hit_rates = []
    pnl_means = []
    # El holdout TWAP dura pocos días. Bloques de 1 día UTC conservan la dependencia dentro del día.
    block = 1
    for _ in range(draws):
        sample = []
        while len(sample) < len(items):
            start = rng.randrange(len(keys))
            for offset in range(block):
                sample.extend(days[keys[(start + offset) % len(keys)]])
        sample = sample[: len(items)]
        stats = summarize(sample)
        if stats["hitRate"] is not None:
            hit_rates.append(stats["hitRate"])
        if stats["pnlMean"] is not None:
            pnl_means.append(stats["pnlMean"])
    hit_rates.sort()
    pnl_means.sort()
    def pct(values, q):
        if not values:
            return None
        index = min(len(values) - 1, max(0, int(q * (len(values) - 1))))
        return values[index]
    return {
        "draws": draws,
        "blockDays": block,
        "hitLow": pct(hit_rates, 0.025),
        "hitHigh": pct(hit_rates, 0.975),
        "pnlLow": pct(pnl_means, 0.025),
        "pnlHigh": pct(pnl_means, 0.975),
    }


def main() -> None:
    rows = load_rows()
    if len(rows) < 1000:
        raise SystemExit(f"muestra TWAP insuficiente: {len(rows)}")
    n = len(rows)
    train_end = int(n * 0.70)
    valid_end = int(n * 0.85)
    train, valid, hold = rows[:train_end], rows[train_end:valid_end], rows[valid_end:]
    # Walk-forward on the full series, then score the holdout once.
    scored, _, _ = walk(rows)
    by_start = {item["window_start"]: item for item in scored}
    hold_items = [by_start[row["window_start"]] for row in hold]
    hold_stats = summarize(hold_items)
    boot = block_bootstrap(hold_items)
    # Ship weights fit through every TWAP window, after the holdout was measured.
    _, weights, seen = walk(rows)
    trained_through = rows[-1]["window_start"]
    payload = {
        "version": "2.0",
        "algorithmVersion": "residuo-sobre-mercado/2.0",
        "modelName": learn.MODEL_NAME,
        "trainedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "weights": weights,
        "windowsLearned": seen,
        "windowsUsed": seen,
        "trainedThrough": trained_through,
        "commitSecond": 180,
        "policy": {
            "lock": 180,
            "mode": "gate",
            "reason": "v2 decide solo a los 180 s o después. La puerta pública no cambia.",
        },
        "featureCount": 4,
        "fee": {"headline": FEE, "unit": "USD por contrato de 1 USD"},
        "periods": {
            "train": {"n": len(train), "fromWindow": train[0]["window_start"], "toWindow": train[-1]["window_start"]},
            "validation": {"n": len(valid), "fromWindow": valid[0]["window_start"], "toWindow": valid[-1]["window_start"]},
            "holdout": {"n": len(hold), "fromWindow": hold[0]["window_start"], "toWindow": hold[-1]["window_start"]},
        },
        "sources": {
            "resolution": "Gamma eventMetadata.priceToBeat y finalPrice",
            "btcPath": "Solo historial TWAP60 público de Polymarket. Sin respaldo Binance.",
            "marketProbability": "último fill del token Up en o antes de 180 s",
            "pnlPrice": "fill verificado más comisión de titular $0.01",
            "chainlink": "El stream Chainlink btc-usd-twap-60s exige credenciales. Se usa el historial público de Polymarket.",
        },
        "holdout": {**hold_stats, "bootstrap": boot, "holdoutUsedForSelection": False},
        "note": "Reentrenado solo con ventanas TWAP verificadas. El aprendizaje en vivo sigue desde estos pesos.",
    }
    payload["sha256"] = digest(payload)
    model_dir = ROOT / "model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "pretrained.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (model_dir / "pretrained.sha256").write_text(payload["sha256"] + "\n", encoding="utf-8")
    report = ROOT / "docs" / "backlearning-v2.json"
    report.write_text(json.dumps({"windows": n, "holdout": payload["holdout"], "sha256": payload["sha256"], "weights": weights, "windowsLearned": seen}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"windows": n, "holdout": payload["holdout"], "sha256": payload["sha256"], "seen": seen}, indent=2))


if __name__ == "__main__":
    main()
