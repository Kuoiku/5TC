import unittest

import shadow


class ShadowTests(unittest.TestCase):
    def test_final_minute_uses_the_average_already_fixed(self):
        open_prob = shadow.twap_final_probability(100, 100, 2, 30, None, 0)
        fixed_up = shadow.twap_final_probability(100, 99, 2, 10, 1010, 10)
        self.assertIsNotNone(open_prob)
        self.assertGreater(fixed_up, 0.9)

    def test_cross_horizon_stays_a_note(self):
        note = shadow.cross_horizon(0.62, 0.40, 0.50)
        self.assertEqual(note["side"], "DOWN")
        quiet = shadow.cross_horizon(0.55, 0.54, 0.53)
        self.assertIsNone(quiet["side"])

    def test_shadow_gate_needs_sample_and_positive_interval(self):
        closed = shadow.shadow_gate([0.1] * 10, 9)
        self.assertFalse(closed["gateOpen"])
        opened = shadow.shadow_gate([0.2] * 40, 36)
        self.assertTrue(opened["gateOpen"])


if __name__ == "__main__":
    unittest.main()
