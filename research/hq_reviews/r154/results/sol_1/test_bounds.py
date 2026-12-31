from math import fsum, log
import unittest
from unittest.mock import patch

import numpy as np

from api import bounds, feed, month
from disclosure import interval_evidence, safe_group
from r152 import feed as bootstrap


def fixed_row(actual=(-0.1, 0.2, 0.05), cash_only=False):
    a = 1 - 0.06 * 0.001
    caps, budget = (0.05, 0.04, 0.03), 0.06
    if cash_only:
        actual, caps, budget = (), (), 0.0
        a = 1 - 0.6 * 0.001
    rules = {
        "U": feed.allocate(caps, budget),
        "H": feed.allocate(caps, budget, (1.0, 0.2, 0.1) if caps else ()),
        "B": feed.allocate(caps, budget, (0.0, 0.4, 0.8) if caps else ()),
    }
    return dict(
        actual=actual, caps=caps, budget=budget, hold=(0.0,) * len(caps), total=fsum(caps),
        A=a, ready=bool(caps), p=rules, x=rules.copy(),
        net={k: log(a + feed.change(p, actual)) for k, p in rules.items()},
    )


class BoundsTests(unittest.TestCase):
    def test_partial_last_purchase_and_observed_money_bound(self):
        row = fixed_row()
        top, bottom = row["A"] + 0.009, row["A"] - 0.0045
        r = month(row)
        self.assertAlmostEqual(r["upper_u"], log(top) - row["net"]["U"])
        self.assertAlmostEqual(r["lower_u"], log(bottom) - row["net"]["U"])
        self.assertAlmostEqual(r["gap_B"], log(top) - row["net"]["B"])
        self.assertAlmostEqual(r["cash_width"], 0.0135)
        self.assertAlmostEqual(r["cash_bound"], 0.015)
        self.assertTrue(r["available_choice"])

    def test_equal_negative_returns_keep_choice_without_range(self):
        row = fixed_row((-0.15, -0.15, -0.15))
        r = month(row)
        self.assertTrue(r["available_choice"])
        self.assertEqual(r["cash_width"], 0)
        self.assertEqual(r["upper_u"], 0)
        self.assertEqual(r["lower_u"], 0)
        row.pop("actual")
        with self.assertRaisesRegex(ValueError, "Нет закрытия"):
            month(row)

    def test_interval_includes_common_cash_exit_as_zero(self):
        active = fixed_row()
        cash = fixed_row(cash_only=True)
        draws = np.array([[0, 0], [1, 1]])
        with patch.object(bootstrap, "DAYS", (0, 1, 2)), patch.object(bootstrap, "block_indices", return_value=draws):
            estimate = bounds((active, cash))
        top = month(active)["upper_u"]
        self.assertAlmostEqual(estimate["mean"], top / 2)
        self.assertAlmostEqual(estimate["low"], top * 0.025)
        self.assertAlmostEqual(estimate["high"], top * 0.975)
        self.assertAlmostEqual(estimate["worst"], month(active)["lower_u"] / 2)

    def test_disclosure_of_recoverable_sparse_difference(self):
        common = np.arange(32) / 32
        spikes = np.zeros(32)
        spikes[[0, 5, 12, 31]] = 1
        self.assertFalse(safe_group([common], [2 * common + spikes]))
        with patch.object(feed, "block_indices", return_value=np.array([[0, 0], [1, 1]])):
            lo, hi = interval_evidence(np.array([1.0, 2.0]))
        self.assertAlmostEqual(fsum(lo), 1.025)
        self.assertAlmostEqual(fsum(hi), 1.975)


if __name__ == "__main__":
    unittest.main()
