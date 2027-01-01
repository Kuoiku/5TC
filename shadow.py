"""Shadow measurements that do not change the public UP/DOWN decision.

1. Final-minute TWAP probability, using the part of the 60 s average already fixed.
2. The live price is the public Polymarket TWAP60 history, not the paid Chainlink stream.
3. Cross-horizon check against the BTC 15-minute and 1-hour Polymarket books.

A shadow side may replace the public decision only after the same gate used
by the learned model: enough resolved shadow bets, and both the hit-rate and
the fee-adjusted P&L intervals stay above zero.
"""
from __future__ import annotations

import math
from typing import Any

import learn

MIN_SHADOW_BETS = 40


def norm_cdf(z: float) -> float:
    t = 1 / (1 + 0.2316419 * abs(z))
    d = 0.3989423 * math.exp(-z * z / 2)
    p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))))
    return 1 - p if z > 0 else p


def twap_final_probability(
    price: float | None,
    strike: float | None,
    sigma1m: float | None,
    secs_left: float | None,
    observed_sum: float | None,
    observed_n: int,
) -> float | None:
    """P(final 60 s TWAP >= price to beat).

    Before the final minute the whole average is still unknown, so the
    probability uses the live TWAP and the time left. Inside the final minute,
    observed_sum / observed_n is the part already fixed. The unresolved part
    is the remaining seconds. This uses the public TWAP path as a proxy for
    the Chainlink prints; it is not the paid data stream.
    """
    if price is None or strike is None or sigma1m is None or secs_left is None:
        return None
    if price <= 0 or strike <= 0 or sigma1m < 0 or secs_left < 0 or secs_left > 300:
        return None
    step = sigma1m / math.sqrt(60)
    if secs_left >= 60 or observed_n <= 0 or observed_sum is None:
        mean = price
        sd = step * math.sqrt(max(secs_left, 1e-6))
        return norm_cdf((mean - strike) / max(sd, 1e-9))
    fixed = min(60, max(0, 60 - int(secs_left)))
    # observed_n counts stored samples; scale the known sum onto the fixed seconds.
    known_avg = observed_sum / observed_n
    remain = max(1, 60 - fixed)
    # The final TWAP is (known * fixed + future_avg * remain) / 60.
    # Future average is centered on the live price.
    mean = (known_avg * fixed + price * remain) / 60
    sd = step * math.sqrt(remain ** 3 / (3 * 60 * 60))
    return norm_cdf((mean - strike) / max(sd, 1e-9))


def cross_horizon(p5: float | None, p15: float | None, p1h: float | None) -> dict[str, Any]:
    """Compare the three books. A gap is noted; it does not flip the public side."""
    notes = []
    side = None
    if p5 is None:
        return {"side": None, "note": "Falta el libro de 5 minutos.", "gap": None}
    if p15 is not None and abs(p5 - p15) >= 0.12:
        notes.append(f"5m y 15m discrepan {abs(p5 - p15):.2f}")
    if p1h is not None and abs(p5 - p1h) >= 0.15:
        notes.append(f"5m y 1h discrepan {abs(p5 - p1h):.2f}")
    # Shadow side follows the 5m book unless a longer book is clearly the other way
    # and the 5m price is near even. Still shadow-only.
    anchor = p15 if p15 is not None else p1h
    if anchor is not None and p5 >= 0.5 and anchor < 0.42:
        side = "DOWN"
        notes.append("el horizonte largo no confirma el UP de 5m")
    elif anchor is not None and p5 < 0.5 and anchor > 0.58:
        side = "UP"
        notes.append("el horizonte largo no confirma el DOWN de 5m")
    return {
        "side": side,
        "note": "; ".join(notes) if notes else "Los horizontes 5m, 15m y 1h no muestran una discrepancia grande.",
        "gap": None if anchor is None else p5 - anchor,
        "p15": p15,
        "p1h": p1h,
    }


def idea_rows(rows: list[dict[str, Any]], side_key: str, prob_key: str) -> list[dict[str, Any]]:
    """Turn resolved shadow rows into the same shape the public gate scores."""
    out = []
    for row in rows:
        if row.get("outcome") not in ("UP", "DOWN"):
            continue
        prob = row.get(prob_key)
        if prob is None:
            continue
        side = row.get(side_key)
        out.append({
            "outcome": row["outcome"],
            "p_learned": float(prob),
            "p_market": row.get("p_market"),
            "shadow_side": side if side in ("UP", "DOWN") else "ABSTENERSE",
            "ask_up": row.get("ask_up"),
            "ask_down": row.get("ask_down"),
        })
    return out


def promoted_side(
    model_gate_open: bool,
    model_side: str,
    twap_rows: list[dict[str, Any]],
    cross_rows: list[dict[str, Any]],
    twap_side: str | None,
    cross_side: str | None,
) -> str:
    """Ideas stay in shadow unless the current public gate opens on their own bets."""
    if model_gate_open:
        return model_side if model_side in ("UP", "DOWN") else "WAIT"
    opened = []
    if learn.evaluate(idea_rows(twap_rows, "twap_side", "p_twap")).get("gateOpen") and twap_side in ("UP", "DOWN"):
        opened.append(twap_side)
    if learn.evaluate(idea_rows(cross_rows, "cross_side", "p_cross")).get("gateOpen") and cross_side in ("UP", "DOWN"):
        opened.append(cross_side)
    if len(opened) == 1:
        return opened[0]
    if len(opened) == 2 and opened[0] == opened[1]:
        return opened[0]
    return "WAIT"


def shadow_gate(pnls: list[float], hits: int) -> dict[str, Any]:
    """Same shape as the public gate: CI above zero and enough sample."""
    n = len(pnls)
    mean, lo, hi = learn.mean_ci(pnls)
    hit_lo, hit_hi = learn.wilson(hits, n)
    open_ = n >= MIN_SHADOW_BETS and lo is not None and lo > 0 and hit_lo is not None and hit_lo > 0.5
    return {
        "n": n,
        "pnlMean": mean,
        "pnlLow": lo,
        "pnlHigh": hi,
        "hitLow": hit_lo,
        "hitHigh": hit_hi,
        "gateOpen": open_,
    }
