import unittest

import decide
import learn


class DecideTests(unittest.TestCase):
    def test_page_rounding_matches_polymarket_text(self):
        self.assertEqual(decide.page_price(49173.65749705389), "$49,173.66")
        self.assertEqual(decide.page_price(49188.303121852405), "$49,188.30")
        self.assertTrue(decide.prices_match(49176.59060472747, 49176.59060472747))
        self.assertFalse(decide.prices_match(49176.59, 49180.00))

    def test_lock_never_before_180_and_waits_if_data_missing(self):
        self.assertFalse(decide.should_lock(40, 180, True))
        self.assertFalse(decide.should_lock(179, 180, True))
        self.assertTrue(decide.should_lock(180, 180, True))
        self.assertTrue(decide.should_lock(180, 180, False))
        self.assertTrue(decide.should_lock(299, 180, False))
        self.assertFalse(decide.should_lock(300, 180, True))
        self.assertEqual(decide.commit_second(90), 180)

    def test_minute_three_locks_model_up_or_down(self):
        side, confidence = decide.public_model_decision(0.62, 0.55, 0.51, 101, 100)
        self.assertEqual(side, "UP")
        self.assertAlmostEqual(confidence, 0.51)
        side, confidence = decide.public_model_decision(0.41, 0.55, 0.40, 99, 100)
        self.assertEqual(side, "DOWN")
        self.assertAlmostEqual(confidence, 0.60)
        side, confidence = decide.public_model_decision(None, None, None, 101, 100)
        self.assertEqual(side, "UP")
        self.assertIsNotNone(confidence)
        side, confidence = decide.public_model_decision(None, None, None, None, None)
        self.assertIsNone(side)
        self.assertIsNone(confidence)
        self.assertNotIn(side, ("WAIT", "ABSTENERSE"))

    def test_public_side_follows_displayed_probability_not_learned_edge(self):
        side, confidence = decide.public_model_decision(0.5012795903410082, 0.002, 0.011, 47164.31, 47207.73)
        self.assertEqual(side, "DOWN")
        self.assertAlmostEqual(confidence, 0.989)
        self.assertEqual(f"{confidence * 100:.1f}", "98.9")
        side, confidence = decide.public_model_decision(0.4987204096589918, 0.998, 0.989, 47207.73, 47164.31)
        self.assertEqual(side, "UP")
        self.assertAlmostEqual(confidence, 0.989)
        self.assertEqual(f"{confidence * 100:.1f}", "98.9")

    def test_timing_uses_only_resolved_samples(self):
        samples = []
        for index in range(8):
            samples.append({
                "outcome": "UP",
                "ticks": [
                    {"elapsed": 180, "side": "DOWN", "pnl": -0.5},
                    {"elapsed": 210, "side": "UP", "pnl": 0.4},
                ],
            })
        chosen = decide.choose_timing(samples)
        self.assertEqual(chosen["commitSecond"], 210)
        early = decide.choose_timing(samples[:3])
        self.assertEqual(early["commitSecond"], decide.DEFAULT_COMMIT_S)

    def test_abstention_ticks_do_not_collapse_timing_to_zero(self):
        samples = []
        for _ in range(12):
            samples.append({
                "outcome": "UP",
                "ticks": [
                    {"elapsed": 0, "side": "ABSTENERSE", "pnl": 0.0},
                    {"elapsed": 90, "side": "ABSTENERSE", "pnl": 0.0},
                    {"elapsed": 180, "side": "ABSTENERSE", "pnl": 0.0},
                ],
            })
        chosen = decide.choose_timing(samples)
        self.assertEqual(chosen["commitSecond"], decide.DEFAULT_COMMIT_S)
        self.assertEqual(chosen["samples"], 0)

    def test_timing_scores_shadow_bets_after_the_lock(self):
        samples = []
        for _ in range(8):
            samples.append({
                "outcome": "UP",
                "ticks": [
                    {"elapsed": 180, "side": "WAIT", "shadow": "DOWN", "pnl": -0.5},
                    {"elapsed": 210, "side": "WAIT", "shadow": "UP", "pnl": 0.4},
                ],
            })
        chosen = decide.choose_timing(samples)
        self.assertEqual(chosen["commitSecond"], 210)

    def test_loss_names_misleading_signal_and_abstain_has_zero_pnl(self):
        weights = [0.0, 0.2, 0.0, 0.0]
        feats = [1.0, 1.0, 0.0, 0.5]
        report = decide.postmortem(
            side="UP",
            outcome="DOWN",
            p_up=0.7,
            p_market=0.55,
            confidence=0.7,
            decision_at="2026-12-31T00:01:30+00:00",
            elapsed=90,
            price_to_beat=100,
            live_price=101,
            final_price=99,
            ask_up=0.55,
            ask_down=0.47,
            weights=weights,
            feats=feats,
            pnl=-0.56,
        )
        self.assertEqual(report["verdict"], "loss")
        self.assertIn("fisica-menos-mercado", report["misleading"])
        self.assertEqual(decide.locked_pnl("ABSTENERSE", "UP", 0.5, 0.5, learn.fee_cost), 0.0)

    def test_lessons_need_a_few_windows(self):
        rows = []
        for _ in range(4):
            rows.append({
                "verdict": "abstain-miss",
                "elapsed": 20,
                "priceToBeat": 100,
                "livePrice": 100.01,
                "askUp": 0.5,
                "askDown": 0.5,
                "side": "ABSTENERSE",
            })
        found = decide.lessons(rows)
        self.assertTrue(any(item["condition"] == "decidió antes de 60 s" for item in found))


if __name__ == "__main__":
    unittest.main()
