import unittest

import learn


def row(start, outcome, p_up, ask_up, ask_down, spot=100.0, strike=100.0):
    return {
        "window_start": start,
        "recorded_at": "2026-12-31T00:00:20+00:00",
        "p_up": p_up,
        "ask_up": ask_up,
        "ask_down": ask_down,
        "bid_up": max(0.01, ask_up - 0.01),
        "bid_down": max(0.01, ask_down - 0.01),
        "spread_up": 0.01,
        "spot": spot,
        "strike": strike,
        "price_to_beat": strike,
        "outcome": outcome,
    }


class LearnTests(unittest.TestCase):
    def test_first_forecast_stays_on_the_market(self):
        item = row(1000, "UP", 0.90, 0.40, 0.62, spot=101)
        market = learn.market_prob(item)
        p = learn.predict(learn.blank_weights(), learn.features(item), market, 0)
        self.assertAlmostEqual(p, market, places=6)

    def test_forecast_does_not_use_its_own_outcome(self):
        weights = learn.blank_weights()
        first = row(1000, "UP", 0.62, 0.55, 0.47, spot=100.4)
        feats = learn.features(first)
        market = learn.market_prob(first)
        before = learn.predict(weights, feats, market, 4)
        updated = learn.update(weights, feats, market, 1.0, 4)
        after = learn.predict(updated, feats, market, 5)
        self.assertNotEqual(before, after)
        self.assertEqual(before, learn.predict(weights, feats, market, 4))

    def test_update_step_is_capped(self):
        weights = [0.0, 0.0, 0.0, 0.0]
        feats = [1.0, 1.0, 1.0, 1.0]
        nxt = learn.update(weights, feats, 0.5, 0.0, 0)
        for old, new in zip(weights, nxt):
            self.assertLessEqual(abs(new - old), learn.MAX_STEP + 1e-12)

    def test_edge_threshold_loosens_as_sample_grows(self):
        self.assertGreater(learn.edge_min(0), learn.edge_min(1500))
        self.assertGreater(learn.edge_min(1500), learn.edge_min(3000))
        self.assertAlmostEqual(learn.edge_min(3000), 0.04)

    def test_gate_stays_closed_on_small_sample(self):
        forecasts = []
        weights = learn.blank_weights()
        seen = 0
        for i in range(30):
            item = row(1000 + i * 300, "UP" if i % 2 == 0 else "DOWN", 0.55, 0.48, 0.54)
            market = learn.market_prob(item)
            p = learn.predict(weights, learn.features(item), market, seen)
            forecasts.append({**item, "p_learned": p, "p_market": market})
            weights = learn.update(weights, learn.features(item), market, 1.0 if item["outcome"] == "UP" else 0.0, seen)
            seen += 1
        stats = learn.evaluate(forecasts)
        self.assertFalse(stats["gateOpen"])
        self.assertEqual(stats["windowsLearned"], 30)
        self.assertIn("recommendedHitLow", stats)
        self.assertIn("coverage", stats)
        self.assertTrue(stats["gateReasons"])
        self.assertEqual(stats["targetWindows"], 3000)

    def test_walk_forward_uses_only_prior_outcomes(self):
        rows = [
            row(1000, "UP", 0.7, 0.6, 0.42, spot=101),
            row(1300, "DOWN", 0.4, 0.4, 0.62, spot=99),
        ]
        weights = learn.blank_weights()
        first = learn.predict(weights, learn.features(rows[0]), learn.market_prob(rows[0]), 0)
        weights = learn.update(weights, learn.features(rows[0]), learn.market_prob(rows[0]), 1.0, 0)
        second = learn.predict(weights, learn.features(rows[1]), learn.market_prob(rows[1]), 1)
        fresh = learn.blank_weights()
        self.assertEqual(first, learn.predict(fresh, learn.features(rows[0]), learn.market_prob(rows[0]), 0))
        self.assertNotEqual(second, learn.predict(fresh, learn.features(rows[1]), learn.market_prob(rows[1]), 0))

    def test_closed_gate_still_counts_shadow_bets(self):
        forecasts = []
        for i in range(50):
            outcome = "UP" if i % 2 == 0 else "DOWN"
            forecasts.append({
                "outcome": outcome,
                "p_learned": 0.92 if outcome == "UP" else 0.08,
                "p_market": 0.55 if outcome == "UP" else 0.45,
                "ask_up": 0.40,
                "ask_down": 0.40,
                "decision": "ABSTENERSE",
                "shadow_side": outcome,
            })
        stats = learn.evaluate(forecasts)
        self.assertEqual(stats["recommendedN"], 50)
        self.assertFalse(stats["gateOpen"])
        self.assertTrue(any("3000" in reason for reason in stats["gateReasons"]))

    def test_legacy_abstain_without_shadow_uses_locked_edge(self):
        forecasts = [{
            "outcome": "UP",
            "p_learned": 0.92,
            "p_market": 0.55,
            "ask_up": 0.40,
            "ask_down": 0.62,
            "decision": "ABSTENERSE",
        }]
        stats = learn.evaluate(forecasts)
        self.assertEqual(stats["recommendedN"], 1)

    def test_three_thousand_shadow_windows_can_open_the_gate(self):
        forecasts = []
        for i in range(3000):
            outcome = "UP" if i % 2 == 0 else "DOWN"
            forecasts.append({
                "outcome": outcome,
                "p_learned": 0.93 if outcome == "UP" else 0.07,
                "p_market": 0.58 if outcome == "UP" else 0.42,
                "ask_up": 0.42,
                "ask_down": 0.42,
                "decision": "ABSTENERSE",
                "shadow_side": outcome,
            })
        stats = learn.evaluate(forecasts)
        self.assertEqual(stats["windowsLearned"], 3000)
        self.assertGreaterEqual(stats["recommendedN"], 40)
        self.assertTrue(stats["gateOpen"])
        self.assertTrue(all(row["decision"] == "ABSTENERSE" for row in forecasts))


if __name__ == "__main__":
    unittest.main()
