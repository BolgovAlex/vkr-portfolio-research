"""Авторские пробы точного касания и пересечения ступени количества"""

import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130.results.sol_2.api import prepare_prices
from r131.results.sol_4.api import target_weights
from r131.results.sol_4.test_size import frames
from r132 import feed
from r132.results.sol_4.api import first_drop_bp, lot_at, verify_point

F = Fraction


class ThresholdTest(unittest.TestCase):
    def test_exact_five_bp_touch_and_next_grid_point(self):
        job, signal, frame = frames()
        x, nav = (0.1, 0.05), 100.05
        self.assertEqual(first_drop_bp(F("10.005"), F(10)), 5)
        self.assertEqual(lot_at(F("10.005"), F(10), F("5.000001")), 0)
        weights = target_weights(job, signal, x)
        _, entries = prepare_prices(signal, weights, frame)
        prices = {key: row["price"] for key, row in entries.items()}
        for bp, expected in ((1, 1), (5, 1), (10, 0)):
            with self.subTest(bp=bp):
                result = feed.size_at(job, signal, x, nav, frame, bp)
                verify_point(weights, prices, F(str(nav)), bp, result)
                self.assertEqual(result["quantities"], {"A": expected, "B": None, "C": 0})

    def test_zero_threshold_and_too_small_to_buy(self):
        self.assertEqual(first_drop_bp(F(20), F(10)), 0)
        self.assertEqual(lot_at(F(20), F(10), 1), 1)
        self.assertEqual(lot_at(F(20), F(10), 0), 2)
        self.assertIsNone(first_drop_bp(F(1, 10000), F(10)))
        self.assertEqual(lot_at(F(1, 10000), F(10), 100), 0)

    def test_unknown_price_and_tiny_positive_goal_remain_distinct(self):
        job, signal, frame = frames()
        result = feed.size_at(job, signal, (1e-14, 1e-14), 100, frame, 100)
        self.assertEqual(result["quantities"], {"A": 0, "B": None, "C": 0})
        self.assertEqual(result["unpriced"], F(1, 10**14))
        self.assertIsNone(first_drop_bp(F(1), None))
        self.assertEqual(lot_at(F(0), None, 25), 0)

    def test_monotonicity_and_budget_decomposition(self):
        job, signal, frame = frames()
        x, nav = (0.1, 0.05), 200
        w = target_weights(job, signal, x)
        _, entries = prepare_prices(signal, w, frame)
        prices = {key: row["price"] for key, row in entries.items()}
        quantities = []
        for bp in feed.BPS:
            result = feed.size_at(job, signal, x, nav, frame, bp)
            verify_point(w, prices, F(nav), bp, result)
            quantities.append(result["quantities"]["A"])
        self.assertEqual(quantities, sorted(quantities, reverse=True))
        self.assertEqual(result["whole"], F(101, 2000))
        self.assertEqual(result["buy_fee"], F(303, 20_000_000))
        self.assertEqual(result["reserve"] + result["buy_fee"] + result["unpriced"] + result["whole"], 1)

    def test_later_price_does_not_change_frozen_target_or_entry(self):
        job, signal, frame = frames()
        x = (0.1, 0.05)
        target = target_weights(job, signal, x)
        later = frame["nominal"][0] | {"date": frame["span"][2], "price": "80000"}
        changed = deepcopy(frame)
        changed["nominal"].append(later)
        self.assertEqual(feed.size_at(job, signal, x, 203, changed, 100),
                         feed.size_at(job, signal, x, 203, frame, 100))
        self.assertEqual(target_weights(job, signal, x), target)

    def test_does_not_spend_missing_budget_for_fee(self):
        job, signal, frame = frames()
        w = target_weights(job, signal, (1.0, 0))
        _, entries = prepare_prices(signal, w, frame)
        prices = {key: row["price"] for key, row in entries.items()}
        result = feed.size_at(job, signal, (1.0, 0), 100, frame, 0)
        with self.assertRaisesRegex(ValueError, "не хватает"):
            verify_point(w, prices, F(100), 0, result)


if __name__ == "__main__":
    unittest.main()
