"""One locked decision per window, timing, and local post-mortems.

The model may wait up to 180 seconds after the window opens. Once it locks
UP, DOWN, or ABSTENERSE, that decision and the price recorded with it never
change. Later windows can learn a better second to commit, using only
windows that already resolved.
"""
from __future__ import annotations

import json
import math
from typing import Any

DEADLINE_S = 180
WINDOW_S = 300
DEFAULT_COMMIT_S = 180
BUCKETS = list(range(DEADLINE_S, WINDOW_S, 15))
MIN_TIMING_WINDOWS = 8
WAIT = "WAIT"


def is_wait(side: Any) -> bool:
    return side not in ("UP", "DOWN")


def public_side(side: Any) -> str:
    return side if side in ("UP", "DOWN") else WAIT


def page_price(value: float | None) -> str | None:
    """Same two-decimal money text Polymarket prints for BTC."""
    if value is None or not math.isfinite(value):
        return None
    return f"${value:,.2f}"


def prices_match(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return False
    return page_price(left) == page_price(right)


def commit_second(raw: Any) -> int:
    """v2 decides at 180 s or later, never before. Earlier learned seconds are ignored."""
    try:
        second = int(raw)
    except (TypeError, ValueError):
        second = DEFAULT_COMMIT_S
    return max(DEADLINE_S, min(WINDOW_S - 1, second))


def should_lock(elapsed: float, chosen: int, ready: bool) -> bool:
    """Desde el minuto 3 se puede bloquear UP o DOWN. chosen y ready ya no retrasan el lado público."""
    del chosen, ready
    return DEADLINE_S <= elapsed < WINDOW_S


def clock_elapsed(now: float, window_start: int) -> float:
    """Segundos de la ventana según el reloj, no según el último sondeo."""
    return max(0.0, float(now) - float(window_start))


# Holdout TWAP: bloqueo anticipado solo si el lado es muy claro. Umbrales por tramo.
# (desde, hasta, probabilidad mínima del lado, |z| mínimo, precio mínimo del favorito)
EARLY_BUCKETS = (
    (60, 90, 0.995, 3.5, 0.98),
    (90, 120, 0.99, 3.0, 0.97),
    (120, 150, 0.98, 2.5, 0.97),
    (150, 180, 0.97, 2.0, 0.97),
)


def model_sd(sigma: float, secs_left: float) -> float | None:
    """Misma desviación que prob_up, en dólares."""
    if sigma is None or secs_left is None or sigma < 0 or secs_left < 0 or secs_left > WINDOW_S:
        return None
    scale = 0.94 * sigma / math.sqrt(60)
    if secs_left >= 60:
        return scale * math.sqrt(max(0.0, secs_left - 40))
    return scale * math.sqrt(secs_left ** 3 / 10800)


def early_decision(
    elapsed: Any,
    p_up: Any,
    live: Any,
    beat: Any,
    sigma: Any,
    p_market: Any,
) -> tuple[str | None, float | None]:
    """UP o DOWN antes de 180 s solo si modelo, distancia y mercado coinciden con un listón alto.

    Si falta un dato, no hay bloqueo anticipado. El lado es el del modelo.
    """
    elapsed_n = _finite(elapsed)
    p_up_n = _finite(p_up)
    live_n = _finite(live)
    beat_n = _finite(beat)
    sigma_n = _finite(sigma)
    market_n = _finite(p_market)
    if None in (elapsed_n, p_up_n, live_n, beat_n, sigma_n, market_n):
        return None, None
    if elapsed_n < 60 or elapsed_n >= DEADLINE_S or live_n <= 0 or beat_n <= 0:
        return None, None
    bucket = next((item for item in EARLY_BUCKETS if item[0] <= elapsed_n < item[1]), None)
    if bucket is None:
        return None, None
    _, _, p_min, z_min, m_min = bucket
    side = "UP" if p_up_n >= 0.5 else "DOWN"
    confidence = confidence_of(p_up_n, side)
    market_side = "UP" if market_n >= 0.5 else "DOWN"
    market_conf = market_n if market_side == "UP" else 1 - market_n
    if confidence is None or confidence < p_min or market_side != side or market_conf < m_min:
        return None, None
    if (live_n >= beat_n) != (side == "UP"):
        return None, None
    sd = model_sd(sigma_n, WINDOW_S - elapsed_n)
    if sd is None or sd <= 0:
        return None, None
    if abs(live_n - beat_n) / sd < z_min:
        return None, None
    return side, confidence


def next_lock(
    elapsed: Any,
    already_locked: bool,
    p_up: Any,
    live: Any,
    beat: Any,
    sigma: Any,
    p_market: Any,
    fallback_side: str | None = None,
    fallback_confidence: float | None = None,
) -> tuple[str | None, float | None, bool]:
    """Primer bloqueo de la ventana. Si ya está bloqueada, no cambia."""
    if already_locked:
        return None, None, False
    side, confidence = early_decision(elapsed, p_up, live, beat, sigma, p_market)
    if side:
        return side, confidence, True
    elapsed_n = _finite(elapsed)
    if elapsed_n is not None and should_lock(elapsed_n, DEADLINE_S, True) and fallback_side in ("UP", "DOWN"):
        return fallback_side, fallback_confidence, False
    return None, None, False


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def public_model_decision(
    p_learned: Any = None,
    p_market: Any = None,
    p_physics: Any = None,
    live: Any = None,
    beat: Any = None,
) -> tuple[str | None, float | None]:
    """Lado público: UP si P(UP) >= 0.5, si no DOWN. La confianza es max(P(UP), P(DOWN)).

    P(UP) es la probabilidad experimental que muestra la mesa. El modelo aprendido
    y la ventaja frente al ask no eligen el lado público.
    """
    live_n = _finite(live)
    beat_n = _finite(beat)
    market_n = _finite(p_market)
    physics_n = _finite(p_physics)
    learned_n = _finite(p_learned)
    if live_n is None and beat_n is None and market_n is None and physics_n is None and learned_n is None:
        return None, None
    probability = physics_n if physics_n is not None else learned_n if learned_n is not None else market_n
    if probability is None and live_n is not None and beat_n is not None:
        probability = 0.5 if live_n >= beat_n else 0.499999
    if probability is None:
        return None, None
    side = "UP" if probability >= 0.5 else "DOWN"
    return side, confidence_of(probability, side)


def confidence_of(p_up: float | None, side: str) -> float | None:
    if p_up is None or not math.isfinite(p_up):
        return None
    if side == "UP":
        return p_up
    if side == "DOWN":
        return 1 - p_up
    return max(p_up, 1 - p_up)


def locked_pnl(side: str, outcome: str, ask_up: float | None, ask_down: float | None, fee_cost) -> float | None:
    if side not in ("UP", "DOWN"):
        return 0.0
    ask = ask_up if side == "UP" else ask_down
    if ask is None or ask < 0.05 or ask > 0.95:
        return None
    cost = fee_cost(ask)
    if cost is None:
        return None
    return (1 - cost) if side == outcome else -cost


def choose_timing(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the commit second with the best fee-adjusted result on resolved windows.

    Each sample is one resolved window's ticks. A tick may only use prices
    stored at that second. The choice applies to the next window.
    """
    scores: dict[int, list[float]] = {bucket: [] for bucket in BUCKETS}
    for sample in samples:
        outcome = sample.get("outcome")
        ticks = sample.get("ticks") or []
        if outcome not in ("UP", "DOWN") or not ticks:
            continue
        for bucket in BUCKETS:
            tick = _tick_near(ticks, bucket)
            if not tick:
                continue
            side = tick.get("shadow") or tick.get("side") or "ABSTENERSE"
            if side not in ("UP", "DOWN"):
                continue
            pnl = tick.get("pnl")
            if pnl is None:
                continue
            scores[bucket].append(float(pnl))
    ranked = []
    for bucket, values in scores.items():
        if len(values) < MIN_TIMING_WINDOWS:
            continue
        ranked.append((sum(values) / len(values), len(values), bucket))
    if not ranked:
        return {
            "commitSecond": DEFAULT_COMMIT_S,
            "samples": 0,
            "reason": "Todavía no hay suficientes apuestas en papel con ticks para cambiar el segundo de decisión. No se decide antes de 180 s.",
        }
    ranked.sort(key=lambda item: (item[0], item[1], -item[2]), reverse=True)
    best_mean, best_n, best_bucket = ranked[0]
    return {
        "commitSecond": best_bucket,
        "samples": best_n,
        "meanPnl": best_mean,
        "reason": f"Con {best_n} ventanas resueltas, el segundo {best_bucket} tuvo el mejor P&L medio tras comisión ({best_mean:.3f}).",
    }


def _tick_near(ticks: list[dict[str, Any]], bucket: int) -> dict[str, Any] | None:
    best = None
    best_gap = 8
    for tick in ticks:
        try:
            elapsed = float(tick.get("elapsed"))
        except (TypeError, ValueError):
            continue
        gap = abs(elapsed - bucket)
        if gap <= best_gap:
            best = tick
            best_gap = gap
    return best


FEATURE_NAMES = ("sesgo", "fisica-menos-mercado", "distancia", "tiempo-restante")


def contributions(weights: list[float], feats: list[float]) -> list[dict[str, Any]]:
    rows = []
    for name, weight, feat in zip(FEATURE_NAMES, weights, feats):
        rows.append({"name": name, "weight": weight, "feature": feat, "contribution": weight * feat})
    rows.sort(key=lambda row: abs(row["contribution"]), reverse=True)
    return rows


def postmortem(
    *,
    side: str,
    outcome: str,
    p_up: float | None,
    p_market: float | None,
    confidence: float | None,
    decision_at: str | None,
    elapsed: float | None,
    price_to_beat: float | None,
    live_price: float | None,
    final_price: float | None,
    ask_up: float | None,
    ask_down: float | None,
    weights: list[float],
    feats: list[float],
    pnl: float | None,
) -> dict[str, Any]:
    parts = contributions(weights, feats)
    predicted_up = None if p_up is None else p_up >= 0.5
    outcome_up = outcome == "UP"
    direction_hit = predicted_up is not None and predicted_up == outcome_up
    acted = side in ("UP", "DOWN")
    won = acted and side == outcome
    lost = acted and side != outcome
    drivers = [row for row in parts if abs(row["contribution"]) >= 0.01][:3]
    if not drivers:
        drivers = parts[:2]
    misleading = []
    helpful = []
    for row in parts:
        pushed_up = row["contribution"] > 0
        if abs(row["contribution"]) < 0.005:
            continue
        if pushed_up == outcome_up:
            helpful.append(row["name"])
        else:
            misleading.append(row["name"])
    market_side = None if p_market is None else ("UP" if p_market >= 0.5 else "DOWN")
    luck = bool(won and market_side == outcome and not direction_hit)
    if lost:
        why = (
            "Perdió. Las señales que empujaron al lado equivocado fueron: "
            + (", ".join(misleading) if misleading else "ninguna con peso claro")
            + ". Esas señales quedan penalizadas para no repetir el mismo patrón."
        )
        verdict = "loss"
    elif won and luck:
        why = (
            "Ganó, pero el residuo del modelo no apuntaba al resultado y el mercado sí. "
            "Se trata como suerte: no se refuerzan esas señales."
        )
        verdict = "luck"
    elif won:
        why = (
            "Ganó. Las señales que sí empujaron al resultado fueron: "
            + (", ".join(helpful) if helpful else "el ancla del mercado")
            + ". Esas señales se refuerzan."
        )
        verdict = "win"
    elif side == "ABSTENERSE":
        why = (
            "ABSTENERSE. El resultado fue "
            + outcome
            + ". No hay P&L de una apuesta. "
            + (
                "La dirección del modelo habría acertado."
                if direction_hit
                else "La dirección del modelo no habría acertado."
            )
        )
        verdict = "abstain-hit" if direction_hit else "abstain-miss"
    else:
        why = "Sin resultado comparable."
        verdict = "unknown"
    driver_text = ", ".join(
        f"{row['name']} {row['contribution']:+.3f}" for row in drivers
    )
    if isinstance(elapsed, (int, float)) and elapsed < DEADLINE_S:
        minute = int(elapsed) // 60
        second = int(elapsed) % 60
        why += f" Bloqueo anticipado a {minute}:{second:02d}."
    elif isinstance(elapsed, (int, float)):
        why += " Bloqueo en el minuto 3."
    return {
        "side": side,
        "outcome": outcome,
        "verdict": verdict,
        "directionHit": direction_hit,
        "confidence": confidence,
        "pUp": p_up,
        "pMarket": p_market,
        "decisionAt": decision_at,
        "elapsed": elapsed,
        "earlyLock": bool(elapsed is not None and elapsed < DEADLINE_S),
        "priceToBeat": price_to_beat,
        "livePrice": live_price,
        "finalPrice": final_price,
        "askUp": ask_up,
        "askDown": ask_down,
        "pnl": pnl,
        "contributions": parts,
        "misleading": misleading,
        "helpful": helpful,
        "luck": luck,
        "why": why + " Señales en el momento de la decisión: " + driver_text + ".",
    }


def lessons(postmortems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, int]] = {}

    def add(label: str, failed: bool) -> None:
        bucket = groups.setdefault(label, {"n": 0, "fails": 0})
        bucket["n"] += 1
        bucket["fails"] += int(failed)

    for row in postmortems:
        failed = row.get("verdict") in ("loss", "abstain-miss")
        elapsed = row.get("elapsed")
        if isinstance(elapsed, (int, float)):
            if elapsed < 60:
                add("decidió antes de 60 s", failed)
            elif elapsed < 120:
                add("decidió entre 60 y 120 s", failed)
            else:
                add("decidió entre 120 y 180 s", failed)
        beat = row.get("priceToBeat")
        live = row.get("livePrice")
        if isinstance(beat, (int, float)) and isinstance(live, (int, float)) and beat:
            gap = abs(live - beat) / beat
            add("precio muy cerca de la barrera" if gap < 0.0004 else "precio separado de la barrera", failed)
        spread = None
        if row.get("askUp") is not None and row.get("askDown") is not None:
            spread = abs((row["askUp"] + row["askDown"]) - 1)
        if spread is not None:
            add("libro ancho" if spread > 0.04 else "libro estrecho", failed)
        if row.get("side") == "ABSTENERSE":
            add("se abstuvo", failed)
        else:
            add("recomendó un lado", failed)
    ranked = []
    for label, bucket in groups.items():
        if bucket["n"] < 3:
            continue
        ranked.append({
            "condition": label,
            "n": bucket["n"],
            "failRate": bucket["fails"] / bucket["n"],
            "fails": bucket["fails"],
        })
    ranked.sort(key=lambda row: (row["failRate"], row["n"]), reverse=True)
    return ranked[:8]


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
