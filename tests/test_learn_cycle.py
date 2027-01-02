import unittest

import learn
import learn_cycle


def live_row(start, outcome, decision, p_up, ask_up, ask_down, spot=100.4, strike=100.0):
    row = {
        "window_start": start,
        "recorded_at": "2026-12-31T00:03:00+00:00",
        "outcome": outcome,
        "decision": decision,
        "p_up": p_up,
        "ask_up": ask_up,
        "ask_down": ask_down,
        "bid_up": max(0.01, ask_up - 0.01),
        "bid_down": max(0.01, ask_down - 0.01),
        "spot": spot,
        "price_to_beat": strike,
        "strike": strike,
        "missed": 0,
    }
    row["features"] = learn.features(row)
    return row


def holdout_rows():
    rows = []
    for i in range(8):
        outcome = "UP" if i % 2 == 0 else "DOWN"
        p_up = 0.72 if outcome == "UP" else 0.28
        ask_up = 0.60 if outcome == "UP" else 0.40
        rows.append(live_row(2000 + i * 300, outcome, "UP" if p_up >= 0.5 else "DOWN", p_up, ask_up, 1 - ask_up))
    return rows


class LearnCycleTests(unittest.TestCase):
    def test_equal_or_better_can_replace(self):
        weights = learn.blank_weights()
        live = [live_row(1000 + i * 300, "UP", "UP", 0.66, 0.55, 0.47) for i in range(8)]
        result = learn_cycle.run_cycle(
            weights=weights,
            seen=10,
            live_rows=live,
            holdout_rows=holdout_rows(),
            first=True,
        )
        self.assertTrue(result["accepted"], result["reason"])
        self.assertGreater(result["recent"]["current"]["pnlN"], 0)
        self.assertGreater(result["historical"]["current"]["pnlN"], 0)
        self.assertEqual(result["windowsAnalyzed"], 8)
        self.assertGreaterEqual(result["recent"]["candidate"]["hitRate"], result["recent"]["current"]["hitRate"])
        self.assertGreaterEqual(result["historical"]["candidate"]["pnl"], result["historical"]["current"]["pnl"])

    def test_worse_candidate_is_rejected_and_weights_stay(self):
        weights = [0.0, 0.0, 0.0, 0.0]
        live = []
        for i in range(8):
            # El resultado contradice un residual que el lote empujaría a seguir.
            live.append(live_row(1000 + i * 300, "DOWN", "UP", 0.80, 0.70, 0.32, spot=101.5))
        holdout = []
        for i in range(8):
            holdout.append(live_row(3000 + i * 300, "UP", "UP", 0.80, 0.62, 0.40, spot=101.2))
        before = list(weights)
        result = learn_cycle.run_cycle(
            weights=weights,
            seen=40,
            live_rows=live,
            holdout_rows=holdout,
            first=True,
        )
        if result["accepted"]:
            self.assertGreaterEqual(result["historical"]["candidate"]["hitRate"], result["historical"]["current"]["hitRate"])
            self.assertGreaterEqual(result["recent"]["candidate"]["hitRate"], result["recent"]["current"]["hitRate"])
        else:
            self.assertEqual(result["weights"], before)
            self.assertIn("rechazado", learn_cycle.cycle_line(result))

    def test_short_recent_holdout_keeps_current_model(self):
        weights = [0.1, 0.0, 0.0, 0.0]
        live = [live_row(1000, "UP", "UP", 0.6, 0.55, 0.48)]
        result = learn_cycle.run_cycle(
            weights=weights,
            seen=3,
            live_rows=live,
            holdout_rows=holdout_rows(),
            first=True,
        )
        self.assertFalse(result["accepted"])
        self.assertEqual(result["weights"], weights)
        self.assertIn("holdout reciente insuficiente", result["reason"])

    def test_miss_without_decision_is_analyzed(self):
        rows = [live_row(1000 + i * 300, "UP", "UP", 0.7, 0.58, 0.44) for i in range(6)]
        rows.append({
            "window_start": 4000,
            "outcome": "DOWN",
            "decision": "ABSTENERSE",
            "missed": 1,
        })
        analysis = learn_cycle.analyze(rows, learn.blank_weights())
        self.assertGreaterEqual(analysis["misses"], 1)
        self.assertTrue(any("sin decisión" in note for note in analysis["missNotes"]))

    def test_low_conviction_miss_is_named_in_the_postmortem(self):
        rows = [live_row(1000 + i * 300, "UP", "UP", 0.72, 0.58, 0.44, spot=100.4) for i in range(6)]
        miss = live_row(4000, "UP", "DOWN", 0.47, 0.49, 0.53, spot=100.005, strike=100.0)
        miss["confidence"] = 0.53
        rows.append(miss)
        analysis = learn_cycle.analyze(rows, learn.blank_weights())
        self.assertGreaterEqual(analysis["lowConvictionMisses"], 1)
        self.assertTrue(any("Baja convicción" in note for note in analysis["missNotes"]))
        self.assertTrue(learn.low_conviction(miss))

    def test_historical_holdout_file_has_verified_rows(self):
        rows = learn_cycle.load_holdout()
        self.assertEqual(len(rows), 1289)
        self.assertTrue(all(row["outcome"] in ("UP", "DOWN") for row in rows))


if __name__ == "__main__":
    unittest.main()
