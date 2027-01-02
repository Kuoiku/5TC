"""Aprendizaje cada 5 ventanas cerradas, con holdout y versiones.

El modelo nuevo sustituye al actual solo si el acierto y el P&L tras $0.01
quedan iguales o mejores en el holdout reciente y en el holdout histórico.
Si no, se conserva el modelo actual y se guarda el intento.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import learn

BATCH = 5
RECENT_HOLDOUT = 5
FEE = 0.01
ROOT = Path(__file__).resolve().parent
HOLDOUT_PATH = ROOT / "model" / "holdout.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load_holdout(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or HOLDOUT_PATH
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    rows = payload.get("rows") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        feats = row.get("x") or row.get("features")
        outcome = row.get("o") or row.get("outcome")
        if outcome not in ("UP", "DOWN") or not isinstance(feats, list) or len(feats) != 4:
            continue
        fill = _num(row.get("f") if "f" in row else row.get("fillUp"))
        out.append({
            "window_start": row.get("w") or row.get("window_start"),
            "outcome": outcome,
            "features": [float(v) for v in feats],
            "market": _num(row.get("m") if "m" in row else row.get("market")),
            "p_up": _num(row.get("p") if "p" in row else row.get("p_up")),
            "ask_up": fill,
            "ask_down": None if fill is None else 1.0 - fill,
            "decision": None,
            "missed": 0,
        })
    return out


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _features(row: dict[str, Any]) -> list[float] | None:
    raw = row.get("features")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = None
    if isinstance(raw, list) and len(raw) == learn.FEATURE_COUNT:
        try:
            return [float(v) for v in raw]
        except (TypeError, ValueError):
            return None
    if row.get("p_up") is None and row.get("spot") is None:
        return None
    try:
        return learn.features(row)
    except Exception:
        return None


def _market(row: dict[str, Any]) -> float | None:
    if row.get("market") is not None:
        return _num(row.get("market"))
    if row.get("p_market") is not None:
        return _num(row.get("p_market"))
    return learn.market_prob(row)


def can_score(row: dict[str, Any]) -> bool:
    return row.get("outcome") in ("UP", "DOWN") and _features(row) is not None


def score_model(weights: list[float], seen: int, rows: list[dict[str, Any]], blend: bool = False) -> dict[str, Any]:
    hits = 0
    n = 0
    pnl = 0.0
    pnl_n = 0
    low_hits = 0
    low_n = 0
    for row in rows:
        if not can_score(row):
            continue
        feats = _features(row)
        market = _market(row)
        p_up = learn.predict(weights, feats, market, seen)
        if blend:
            p_up = learn.blend_low_conviction(p_up, market, learn.low_conviction(row))
        side = "UP" if p_up >= 0.5 else "DOWN"
        outcome = row["outcome"]
        n += 1
        if side == outcome:
            hits += 1
        if learn.low_conviction(row):
            low_n += 1
            if side == outcome:
                low_hits += 1
        ask = _num(row.get("ask_up") if side == "UP" else row.get("ask_down"))
        cost = learn.fee_cost(ask)
        if cost is None:
            continue
        pnl_n += 1
        pnl += (1.0 - cost) if side == outcome else -cost
    return {
        "n": n,
        "hits": hits,
        "hitRate": (hits / n) if n else None,
        "pnl": pnl if pnl_n else None,
        "pnlN": pnl_n,
        "pnlMean": (pnl / pnl_n) if pnl_n else None,
        "lowN": low_n,
        "lowHits": low_hits,
        "lowHitRate": (low_hits / low_n) if low_n else None,
    }


def public_score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    hits = 0
    n = 0
    misses = 0
    pnl = 0.0
    pnl_n = 0
    for row in rows:
        decision = row.get("decision")
        outcome = row.get("outcome")
        if decision not in ("UP", "DOWN") or outcome not in ("UP", "DOWN"):
            if outcome in ("UP", "DOWN"):
                misses += 1
            continue
        n += 1
        if decision == outcome:
            hits += 1
        else:
            misses += 1
        ask = _num(row.get("ask_up") if decision == "UP" else row.get("ask_down"))
        cost = learn.fee_cost(ask)
        if cost is None:
            continue
        pnl_n += 1
        pnl += (1.0 - cost) if decision == outcome else -cost
    return {
        "decided": n,
        "hits": hits,
        "misses": misses,
        "hitRate": (hits / n) if n else None,
        "pnl": pnl if pnl_n else None,
        "pnlN": pnl_n,
    }


def fit(weights: list[float], seen: int, rows: list[dict[str, Any]]) -> tuple[list[float], int, int]:
    """Mismo paso incremental que el aprendiz anterior, aplicado al lote."""
    nxt = list(weights)
    count = int(seen)
    used = 0
    for row in rows:
        if not can_score(row):
            continue
        feats = _features(row)
        market = _market(row)
        outcome_up = 1.0 if row["outcome"] == "UP" else 0.0
        nxt = learn.update(nxt, feats, market, outcome_up, count)
        count += 1
        side = row.get("decision") if row.get("decision") in ("UP", "DOWN") else "ABSTENERSE"
        verdict = row.get("verdict")
        if not verdict:
            if side in ("UP", "DOWN"):
                verdict = "win" if side == row["outcome"] else "loss"
            else:
                verdict = "abstain-miss"
        nxt = learn.adjust_after_result(nxt, feats, market, outcome_up, count, str(verdict))
        decision = row.get("decision")
        missed = decision not in ("UP", "DOWN") or decision != row["outcome"]
        if learn.low_conviction(row) and missed:
            # Un fallo de baja convicción mueve el residual un paso más, acotado como el resto.
            nxt = learn.update(nxt, feats, market, outcome_up, count)
            count += 1
        used += 1
    return nxt, count, used


def _not_worse(candidate: dict[str, Any], current: dict[str, Any], label: str) -> tuple[bool, str]:
    if not current.get("n") or not candidate.get("n"):
        return False, f"{label}: sin ventanas medibles"
    if candidate["hitRate"] + 1e-12 < current["hitRate"]:
        return False, (
            f"{label}: acierto {candidate['hitRate']:.4f} peor que {current['hitRate']:.4f}"
        )
    if not current.get("pnlN") or not candidate.get("pnlN"):
        return False, f"{label}: P&L tras $0.01 sin muestra comparable"
    if candidate["pnl"] + 1e-9 < current["pnl"]:
        return False, (
            f"{label}: P&L {candidate['pnl']:.4f} peor que {current['pnl']:.4f}"
        )
    return True, f"{label}: igual o mejor"


def analyze(rows: list[dict[str, Any]], weights: list[float]) -> dict[str, Any]:
    hits = []
    misses = []
    for row in rows:
        outcome = row.get("outcome")
        if outcome not in ("UP", "DOWN"):
            continue
        decision = row.get("decision") if row.get("decision") in ("UP", "DOWN") else None
        feats = _features(row)
        market = _market(row)
        item = {
            "window": row.get("window_start"),
            "decision": decision or "sin decisión",
            "outcome": outcome,
            "missed": bool(row.get("missed")),
            "pUp": _num(row.get("p_up")),
            "market": market,
        }
        if decision is None:
            item["why"] = "La ventana cerró sin decisión bloqueada."
            misses.append(item)
            continue
        low = learn.low_conviction(row)
        item["lowConviction"] = low
        if decision == outcome:
            item["why"] = row.get("why") or f"Acierto {decision}."
            if low:
                item["why"] += " Baja convicción: el precio iba cerca del price to beat o la confianza era baja."
            hits.append(item)
            continue
        why = row.get("why")
        if not why and feats is not None:
            parts = []
            names = ("sesgo", "fisica-menos-mercado", "distancia", "tiempo-restante")
            for name, weight, feat in zip(names, weights, feats):
                parts.append((abs(weight * feat), name, weight * feat))
            parts.sort(reverse=True)
            lead = ", ".join(f"{name} {value:+.3f}" for _, name, value in parts[:2])
            move = ""
            spot = _num(row.get("spot") if row.get("spot") is not None else row.get("live_price"))
            beat = _num(row.get("price_to_beat") if row.get("price_to_beat") is not None else row.get("strike"))
            final = _num(row.get("final_price"))
            if spot is not None and beat is not None:
                move = f" Al decidir el TWAP iba {spot - beat:+.2f} contra la barrera."
            if final is not None and beat is not None:
                move += f" El final quedó {final - beat:+.2f}."
            why = f"Falló {decision} y salió {outcome}. Lo que más empujó: {lead}.{move}"
        item["why"] = why or f"Falló {decision} y salió {outcome}."
        if low:
            conf = _num(row.get("confidence"))
            dist = learn.distance_pct(row)
            detail = " Baja convicción"
            if conf is not None:
                detail += f", confianza {conf:.3f}"
            if dist is not None:
                detail += f", distancia {dist:+.4f}% al price to beat"
            detail += ". El sesgo no era claro y el movimiento corto bastó para cruzar la barrera."
            item["why"] += detail
        misses.append(item)
    low_misses = [item for item in misses if item.get("lowConviction")]
    return {
        "hits": len(hits),
        "misses": len(misses),
        "lowConvictionMisses": len(low_misses),
        "lowConvictionHits": sum(1 for item in hits if item.get("lowConviction")),
        "missNotes": [item["why"] for item in (low_misses + [item for item in misses if not item.get("lowConviction")])[:8]],
        "hitNotes": [item["why"] for item in hits[:4]],
    }


def run_cycle(
    *,
    weights: list[float],
    seen: int,
    live_rows: list[dict[str, Any]],
    holdout_rows: list[dict[str, Any]] | None = None,
    first: bool = False,
    blend: bool = False,
) -> dict[str, Any]:
    closed = [row for row in live_rows if row.get("outcome") in ("UP", "DOWN")]
    closed.sort(key=lambda row: int(row.get("window_start") or 0))
    analysis = analyze(closed, weights)
    scored = [row for row in closed if can_score(row)]
    holdout = holdout_rows if holdout_rows is not None else load_holdout()
    recent = scored[-RECENT_HOLDOUT:] if len(scored) >= RECENT_HOLDOUT else []
    recent_ids = {row.get("window_start") for row in recent}
    train = [row for row in scored if row.get("window_start") not in recent_ids]
    current_recent = score_model(weights, seen, recent, blend)
    current_hist = score_model(weights, seen, holdout, blend)
    candidate_w, candidate_seen, used = fit(weights, seen, train)
    plain_recent = score_model(candidate_w, candidate_seen, recent, False)
    plain_hist = score_model(candidate_w, candidate_seen, holdout, False)
    cal_recent = score_model(candidate_w, candidate_seen, recent, True)
    cal_hist = score_model(candidate_w, candidate_seen, holdout, True)
    reasons = []
    accepted = True
    chosen_blend = False
    candidate_recent = plain_recent
    candidate_hist = plain_hist
    if len(closed) < BATCH and not first:
        accepted = False
        reasons.append("todavía no hay 5 ventanas cerradas nuevas")
    if not recent:
        accepted = False
        reasons.append("holdout reciente insuficiente")
    if not holdout:
        accepted = False
        reasons.append("holdout histórico no disponible")
    if accepted:
        plain_ok = _passes(plain_recent, current_recent, plain_hist, current_hist)
        cal_ok = _passes(cal_recent, current_recent, cal_hist, current_hist)
        if cal_ok and (not plain_ok or _not_worse_pair(cal_recent, cal_hist, plain_recent, plain_hist)):
            chosen_blend = True
            candidate_recent = cal_recent
            candidate_hist = cal_hist
            reasons.append("calibración de baja convicción")
        elif plain_ok:
            reasons.append("sin calibración extra")
        else:
            accepted = False
        ok_recent, why_recent = _not_worse(candidate_recent, current_recent, "holdout reciente")
        ok_hist, why_hist = _not_worse(candidate_hist, current_hist, "holdout histórico")
        reasons.extend([why_recent, why_hist])
        accepted = accepted and ok_recent and ok_hist
    if used == 0:
        accepted = False
        reasons.append("ninguna ventana del lote tenía rasgos para aprender")
    low_misses = analysis.get("lowConvictionMisses") or 0
    reasons.append(f"fallos de baja convicción: {low_misses}")
    reason = "; ".join(reasons) if reasons else "sin comparación"
    public = public_score(closed)
    return {
        "at": utc_now(),
        "first": first,
        "windowsAnalyzed": len(closed),
        "trainable": len(scored),
        "trained": used if accepted else 0,
        "accepted": accepted,
        "reason": reason,
        "public": public,
        "analysis": analysis,
        "recent": {"current": current_recent, "candidate": candidate_recent, "n": len(recent)},
        "historical": {"current": current_hist, "candidate": candidate_hist, "n": len(holdout)},
        "weights": candidate_w if accepted else list(weights),
        "seen": candidate_seen if accepted else int(seen),
        "blend": chosen_blend if accepted else bool(blend),
        "candidateWeights": candidate_w,
        "candidateSeen": candidate_seen,
        "candidateBlend": chosen_blend,
        "previousWeights": list(weights),
        "previousSeen": int(seen),
        "previousBlend": bool(blend),
    }


def _passes(recent_c, recent_cur, hist_c, hist_cur) -> bool:
    ok_recent, _ = _not_worse(recent_c, recent_cur, "holdout reciente")
    ok_hist, _ = _not_worse(hist_c, hist_cur, "holdout histórico")
    return ok_recent and ok_hist


def _not_worse_pair(recent_a, hist_a, recent_b, hist_b) -> bool:
    return _not_worse(recent_a, recent_b, "reciente")[0] and _not_worse(hist_a, hist_b, "histórico")[0]


def cycle_line(cycle: dict[str, Any] | None) -> str:
    if not cycle:
        return "Último ciclo: todavía no hay un ciclo de aprendizaje."
    verdict = "aceptado" if cycle.get("accepted") else "rechazado"
    when = cycle.get("at") or "sin fecha"
    n = cycle.get("windowsAnalyzed") or 0
    why = cycle.get("reason") or "sin motivo"
    return f"Último ciclo: {when} · {n} ventanas · {verdict} · {why}"
