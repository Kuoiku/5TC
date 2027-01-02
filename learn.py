"""Walk-forward learner anchored on the Polymarket price.

On the windows stored so far, the market mid beat the physics score, a blend,
and several online logistic models. The live forecast therefore starts at the
market and may add only a small residual learned from earlier outcomes.
A window is recommended only when that forecast clears the ask plus fee by an
edge that shrinks as the sample grows toward 3000 windows.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any

TARGET_WINDOWS = 3000
MIN_WINDOWS = 200
MIN_BETS = 40
Z95 = 1.96
MAX_STEP = 0.04
FORGET = 0.998
L2 = 0.03
SHRINK_PRIOR = 60
RECENT = 40
FEATURE_COUNT = 4
MODEL_NAME = "residuo-sobre-mercado"


HEADLINE_FEE = 0.01  # $0.01 por cada contrato de $1, cifra de titular del usuario.


def fee_cost(ask: float | None) -> float | None:
    """Coste de un contrato que paga $1: el ask más $0.01 de comisión."""
    if ask is None or ask < 0 or ask > 1:
        return None
    return ask + HEADLINE_FEE


def _clip(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _sigmoid(z: float) -> float:
    if z >= 0:
        ez = math.exp(-z)
        return 1 / (1 + ez)
    ez = math.exp(z)
    return ez / (1 + ez)


def _logit(p: float) -> float:
    p = _clip(p, 0.02, 0.98)
    return math.log(p / (1 - p))


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def usable_ask(ask: float | None) -> bool:
    return ask is not None and 0.05 <= ask <= 0.95


def market_prob(row: dict[str, Any]) -> float | None:
    bid_up = _num(row.get("bid_up"))
    ask_up = _num(row.get("ask_up"))
    bid_down = _num(row.get("bid_down"))
    ask_down = _num(row.get("ask_down"))
    if bid_up is not None and ask_up is not None and usable_ask(ask_up):
        return _clip((bid_up + ask_up) / 2, 0.02, 0.98)
    if ask_up is not None and ask_down is not None and usable_ask(ask_up) and usable_ask(ask_down) and (ask_up + ask_down) > 0:
        return _clip(ask_up / (ask_up + ask_down), 0.02, 0.98)
    if usable_ask(ask_up):
        return _clip(ask_up, 0.02, 0.98)
    if bid_down is not None and ask_down is not None and usable_ask(ask_down):
        return _clip(1 - (bid_down + ask_down) / 2, 0.02, 0.98)
    return None


def _open_ask(ask: float | None) -> bool:
    return ask is not None and 0 < ask < 1


def early_market_prob(row: dict[str, Any]) -> float | None:
    """Precio de mercado del bloqueo anticipado. Un ask por encima de 95¢ sigue contando."""
    bid_up = _num(row.get("bid_up"))
    ask_up = _num(row.get("ask_up"))
    bid_down = _num(row.get("bid_down"))
    ask_down = _num(row.get("ask_down"))
    if bid_up is not None and ask_up is not None and _open_ask(ask_up) and 0 < bid_up < 1:
        return _clip((bid_up + ask_up) / 2, 0.01, 0.99)
    if ask_up is not None and ask_down is not None and _open_ask(ask_up) and _open_ask(ask_down) and (ask_up + ask_down) > 0:
        return _clip(ask_up / (ask_up + ask_down), 0.01, 0.99)
    if _open_ask(ask_up):
        return _clip(ask_up, 0.01, 0.99)
    if bid_down is not None and ask_down is not None and _open_ask(ask_down) and 0 < bid_down < 1:
        return _clip(1 - (bid_down + ask_down) / 2, 0.01, 0.99)
    return None


def seconds_left(row: dict[str, Any]) -> float:
    start = _num(row.get("window_start"))
    recorded = row.get("recorded_at")
    if start is None or not recorded:
        return 150.0
    try:
        stamp = datetime.fromisoformat(str(recorded).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 150.0
    return _clip(start + 300 - stamp, 0, 300)


def features(row: dict[str, Any]) -> list[float]:
    market = market_prob(row)
    p_up = _num(row.get("p_up"))
    spot = _num(row.get("spot"))
    strike = _num(row.get("price_to_beat")) or _num(row.get("strike"))
    distance = 0.0
    if spot and strike:
        distance = _clip(((spot - strike) / strike) * 100, -5, 5)
    physics = 0.5 if p_up is None else _clip(p_up, 0.02, 0.98)
    anchor = 0.5 if market is None else market
    return [1.0, _logit(physics) - _logit(anchor), distance, seconds_left(row) / 300]


LOW_CONFIDENCE = 0.60
NEAR_BEAT_PCT = 0.02  # distancia al price to beat, en puntos porcentuales, igual que el rasgo distancia.


def distance_pct(row: dict[str, Any]) -> float | None:
    spot = _num(row.get("spot") if row.get("spot") is not None else row.get("live_price"))
    beat = _num(row.get("price_to_beat") if row.get("price_to_beat") is not None else row.get("strike"))
    if spot is not None and beat not in (None, 0):
        return ((spot - beat) / beat) * 100
    feats = row.get("features")
    if isinstance(feats, str):
        try:
            feats = json.loads(feats)
        except json.JSONDecodeError:
            feats = None
    if isinstance(feats, list) and len(feats) == FEATURE_COUNT:
        return _num(feats[2])
    return None


def low_conviction(row: dict[str, Any]) -> bool:
    """Ventana sin sesgo claro: confianza baja o precio cerca del price to beat."""
    dist = distance_pct(row)
    near = dist is not None and abs(dist) < NEAR_BEAT_PCT
    conf = _num(row.get("confidence"))
    if conf is not None:
        return conf < LOW_CONFIDENCE or near
    p_up = _num(row.get("p_up"))
    if p_up is not None and abs(p_up - 0.5) < 0.10:
        return True
    market = market_prob(row)
    if market is None:
        market = _num(row.get("market") if row.get("market") is not None else row.get("p_market"))
    if market is not None and abs(market - 0.5) < 0.10:
        return True
    return near


def blend_low_conviction(p_up: float, market: float | None, low: bool) -> float:
    """En baja convicción, la probabilidad aprendida se acerca a medias al mercado."""
    if not low:
        return p_up
    anchor = 0.5 if market is None else _clip(market, 0.02, 0.98)
    return _clip(0.5 * p_up + 0.5 * anchor, 0.02, 0.98)


def blank_weights() -> list[float]:
    return [0.0, 0.0, 0.0, 0.0]


def shrink(seen: int) -> float:
    return seen / (seen + SHRINK_PRIOR)


def predict(weights: list[float], feats: list[float], market: float | None, seen: int) -> float:
    anchor = 0.5 if market is None else _clip(market, 0.02, 0.98)
    residual = sum(w * x for w, x in zip(weights, feats))
    z = _logit(anchor) + shrink(seen) * residual
    return _clip(_sigmoid(z), 0.02, 0.98)


def adjust_after_result(weights: list[float], feats: list[float], market: float | None, outcome_up: float, seen: int, verdict: str) -> list[float]:
    """Extra local step after the post-mortem. Luck does not reinforce the residual."""
    if verdict == "luck" or verdict.startswith("abstain"):
        return list(weights)
    updated = update(weights, feats, market, outcome_up, seen)
    if verdict != "loss":
        return updated
    # A loss gets one more bounded step so the same misleading residual is harder to repeat.
    return update(updated, feats, market, outcome_up, seen + 1)


def update(weights: list[float], feats: list[float], market: float | None, outcome_up: float, seen: int) -> list[float]:
    p = predict(weights, feats, market, seen)
    error = p - outcome_up
    rate = 0.06 / (1 + seen / 80)
    nxt = []
    for weight, feat in zip(weights, feats):
        faded = weight * FORGET
        step = _clip(rate * (error * feat + L2 * faded), -MAX_STEP, MAX_STEP)
        nxt.append(faded - step)
    return nxt


def edge_min(seen: int) -> float:
    """Larger edge when the sample is small; 4 points at 3000 windows."""
    progress = min(max(seen, 0), TARGET_WINDOWS) / TARGET_WINDOWS
    return 0.04 + 0.06 * (1 - progress)


def bet_pnl(side: str, outcome: str, ask_up: float | None, ask_down: float | None) -> float | None:
    ask = ask_up if side == "UP" else ask_down
    if not usable_ask(ask):
        return None
    cost = fee_cost(ask)
    if cost is None:
        return None
    return (1 - cost) if side == outcome else -cost


def side_if_edge(p_up: float | None, ask_up: float | None, ask_down: float | None, seen: int) -> str | None:
    if p_up is None:
        return None
    need = edge_min(seen)
    cost_up = fee_cost(ask_up) if usable_ask(ask_up) else None
    cost_down = fee_cost(ask_down) if usable_ask(ask_down) else None
    edge_up = None if cost_up is None else p_up - cost_up
    edge_down = None if cost_down is None else (1 - p_up) - cost_down
    if edge_up is not None and edge_up >= need and (edge_down is None or edge_up >= edge_down):
        return "UP"
    if edge_down is not None and edge_down >= need:
        return "DOWN"
    return None


def wilson(hits: int, n: int, z: float = Z95) -> tuple[float | None, float | None]:
    if n <= 0:
        return None, None
    ph = hits / n
    den = 1 + z * z / n
    centre = (ph + z * z / (2 * n)) / den
    margin = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return max(0.0, centre - margin), min(1.0, centre + margin)


def mean_ci(values: list[float], z: float = Z95) -> tuple[float | None, float | None, float | None]:
    n = len(values)
    if n == 0:
        return None, None, None
    mean = sum(values) / n
    if n < 2:
        return mean, None, None
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    se = math.sqrt(var / n)
    return mean, mean - z * se, mean + z * se


def evaluate(forecasts: list[dict[str, Any]]) -> dict[str, Any]:
    learned = [row for row in forecasts if row.get("outcome") in ("UP", "DOWN") and row.get("p_learned") is not None]
    hits = 0
    brier = 0.0
    market_brier = 0.0
    market_n = 0
    model_pnls: list[float] = []
    market_pnls: list[float] = []
    model_hits = 0
    break_evens: list[float] = []
    buckets: dict[str, dict[str, float]] = {}
    for index, row in enumerate(learned):
        outcome_up = 1.0 if row["outcome"] == "UP" else 0.0
        p = float(row["p_learned"])
        brier += (p - outcome_up) ** 2
        if (p >= 0.5 and row["outcome"] == "UP") or (p < 0.5 and row["outcome"] == "DOWN"):
            hits += 1
        label_edge = min(9, max(0, int(p * 10)))
        label = f"{label_edge * 10}-{label_edge * 10 + 10}%"
        bucket = buckets.setdefault(label, {"n": 0, "predicted": 0.0, "up": 0.0})
        bucket["n"] += 1
        bucket["predicted"] += p
        bucket["up"] += outcome_up
        market = _num(row.get("p_market"))
        if market is not None:
            market_brier += (market - outcome_up) ** 2
            market_n += 1
        ask_up = _num(row.get("ask_up"))
        ask_down = _num(row.get("ask_down"))
        # Threshold uses only windows already resolved before this one.
        seen = index
        # The public decision stays ABSTENERSE while the gate is closed.
        # The gate is scored on the shadow side the model would have taken
        # at the locked price, so resolved paper bets can accumulate.
        shadow = row.get("shadow_side")
        if shadow in ("UP", "DOWN"):
            model_side = shadow
        elif shadow == "ABSTENERSE":
            model_side = None
        else:
            locked = row.get("decision")
            if locked in ("UP", "DOWN"):
                model_side = locked
            else:
                model_side = side_if_edge(p, ask_up, ask_down, seen)
        if model_side:
            pnl = bet_pnl(model_side, row["outcome"], ask_up, ask_down)
            if pnl is not None:
                model_pnls.append(pnl)
                model_hits += int(model_side == row["outcome"])
                ask = ask_up if model_side == "UP" else ask_down
                cost = fee_cost(ask)
                if cost is not None:
                    break_evens.append(cost)
        market_side = side_if_edge(market, ask_up, ask_down, seen)
        if market_side:
            pnl = bet_pnl(market_side, row["outcome"], ask_up, ask_down)
            if pnl is not None:
                market_pnls.append(pnl)
    n = len(learned)
    recent = learned[-RECENT:]
    recent_hits = sum(
        1
        for row in recent
        if (float(row["p_learned"]) >= 0.5 and row["outcome"] == "UP")
        or (float(row["p_learned"]) < 0.5 and row["outcome"] == "DOWN")
    )
    rec_n = len(model_pnls)
    hit_lo, hit_hi = wilson(model_hits, rec_n)
    pnl_mean, pnl_lo, pnl_hi = mean_ci(model_pnls)
    market_mean, market_lo, market_hi = mean_ci(market_pnls)
    model_brier = (brier / n) if n else None
    mkt_brier = (market_brier / market_n) if market_n else None
    break_even = (sum(break_evens) / len(break_evens)) if break_evens else None
    reasons = []
    if n < MIN_WINDOWS:
        reasons.append(f"Hacen falta {MIN_WINDOWS} ventanas aprendidas antes de recomendar; hay {n}.")
    if n < TARGET_WINDOWS:
        reasons.append(f"El veredicto sólido pide unas {TARGET_WINDOWS} ventanas; hay {n}.")
    if rec_n < MIN_BETS:
        reasons.append(f"Hacen falta {MIN_BETS} recomendaciones resueltas; hay {rec_n}.")
    if pnl_lo is None or pnl_lo <= 0:
        reasons.append("El intervalo del P&L tras comisión todavía incluye el cero o es negativo.")
    if hit_lo is None or break_even is None or hit_lo <= break_even:
        reasons.append("El intervalo del acierto en recomendadas no supera el coste medio tras comisión.")
    if model_brier is None or mkt_brier is None or model_brier > mkt_brier:
        reasons.append("El Brier del modelo no mejora al del mercado.")
    # A recommendation stays closed until the solid sample and the intervals agree.
    gate_open = n >= TARGET_WINDOWS and rec_n >= MIN_BETS and pnl_lo is not None and pnl_lo > 0 and hit_lo is not None and break_even is not None and hit_lo > break_even and model_brier is not None and mkt_brier is not None and model_brier <= mkt_brier
    calibration = []
    for i in range(10):
        label = f"{i * 10}-{i * 10 + 10}%"
        bucket = buckets.get(label)
        calibration.append(
            {
                "bucket": label,
                "n": int(bucket["n"]) if bucket else 0,
                "meanPredicted": (bucket["predicted"] / bucket["n"]) if bucket else None,
                "observedUp": (bucket["up"] / bucket["n"]) if bucket else None,
            }
        )
    return {
        "modelName": MODEL_NAME,
        "windowsLearned": n,
        "targetWindows": TARGET_WINDOWS,
        "recentN": len(recent),
        "recentHitRate": (recent_hits / len(recent)) if recent else None,
        "hitRate": (hits / n) if n else None,
        "brier": model_brier,
        "marketBrier": mkt_brier,
        "recommendedN": rec_n,
        "recommendedHits": model_hits,
        "recommendedHitRate": (model_hits / rec_n) if rec_n else None,
        "recommendedHitLow": hit_lo,
        "recommendedHitHigh": hit_hi,
        "coverage": (rec_n / n) if n else None,
        "paperBets": rec_n,
        "pnlAfterFees": sum(model_pnls) if model_pnls else None,
        "pnlMean": pnl_mean,
        "pnlLow": pnl_lo,
        "pnlHigh": pnl_hi,
        "marketBets": len(market_pnls),
        "marketPnlAfterFees": sum(market_pnls) if market_pnls else None,
        "marketPnlMean": market_mean,
        "marketPnlLow": market_lo,
        "marketPnlHigh": market_hi,
        "edgeMin": edge_min(n),
        "calibration": calibration,
        "gateOpen": gate_open,
        "solidVerdict": gate_open,
        "gateReasons": reasons,
        "threshold": {
            "minWindows": MIN_WINDOWS,
            "targetWindows": TARGET_WINDOWS,
            "minBets": MIN_BETS,
            "edgeNow": edge_min(n),
            "note": "ABSTENERSE hasta unas 3000 ventanas, con intervalo de acierto y de P&L tras comisión por encima del mercado. El margen exigido baja de 10 a 4 puntos al crecer la muestra.",
        },
    }


def dumps(weights: list[float]) -> str:
    return json.dumps(weights)


def loads(raw: str | None) -> list[float]:
    if not raw:
        return blank_weights()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return blank_weights()
    if not isinstance(data, list) or len(data) != FEATURE_COUNT:
        return blank_weights()
    out = []
    for value in data:
        number = _num(value)
        out.append(0.0 if number is None else number)
    return out


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
