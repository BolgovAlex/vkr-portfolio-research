from math import log1p
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r153 import feed
from r153.results.sol_4 import api, publication, run


def month():
    return dict(
        c=(0.05,) * 16,
        e=0.05,
        w=dict(V=(0.1,) * 8 + (0.0,) * 8, E=(0.05,) * 16),
        y=dict(V=0.0404, E=0.04),
    )


class FrictionTests(unittest.TestCase):
    def test_fee_absorbs_gross_advantage(self):
        row = month()
        free = api.friction((row,), 0, 0)
        fee = api.friction((row,), 10, 0)
        self.assertAlmostEqual(free["mean"], log1p(0.0404) - log1p(0.04))
        self.assertEqual(free["cost"], 0)
        self.assertAlmostEqual(free["turnover"], 0.8)
        self.assertLess(fee["cost"], 0)
        self.assertLess(fee["mean"], 0)
        self.assertAlmostEqual(fee["mean"], free["mean"] + fee["cost"])

    def test_turnover_components_and_commission_at_execution(self):
        row = month()
        price = api._points(feed, row, 10, 100)
        measured = api._components(price)
        inferred = run._flows(measured["turnover"], 10, 100)
        for key, value in inferred.items():
            self.assertAlmostEqual(value, measured[key], places=13)
        v = price["V"]
        self.assertAlmostEqual(v["commission"], 0.001 * (1.01 * v["buys"] + 0.99 * v["sales"]))
        self.assertAlmostEqual(v["slippage"], 0.01 * (v["buys"] + v["sales"]))

    def test_outcome_is_read_after_reprice(self):
        action = feed.point
        calls = []

        def actual_point(*args):
            calls.append(args)
            return action(*args)

        class Signal(dict):
            def __getitem__(self, key):
                if key == "y" and len(calls) != 2:
                    raise AssertionError("Исход до фиксации расходов")
                return super().__getitem__(key)

        with patch.object(feed, "point", side_effect=actual_point):
            result = api.friction((Signal(month()),), 10, 1)
        self.assertLess(result["cost"], 0)

    def test_common_paid_exit_has_exact_zero_difference(self):
        row = dict(c=(), e=0.2, w=dict(V=(), E=()), y=dict(V=0.0, E=0.0))
        self.assertEqual(api.friction((row,), 50, 100), dict(mean=0.0, cost=0.0, turnover=0.0))
        self.assertGreater(api._points(feed, row, 50, 100)["E"]["commission"], 0)

    def test_neighbor_signs_can_flip_twice_on_one_axis(self):
        raw = {rate: np.full(16, 0.01) for rate in api.GRID}
        raw[(3, 0)] *= -1
        vis = {rate: dict(net_sign=run._sign(sum(values))) for rate, values in raw.items()}
        pairs = run._neighbor_changes(raw, vis, api, publication)
        flipped = [(pair["left"], pair["right"]) for pair in pairs["fee"] if pair["status"] == "FLIP"]
        self.assertEqual(flipped, [([0, 0], [3, 0]), ([3, 0], [5, 0])])

    def test_sign_can_follow_from_public_totals_without_hidden_mean(self):
        row = dict(fee_bp=10, slip_bp=1, gross_bp=dict(value=-1.5), turnover_pp=dict(value=-4.0))
        self.assertEqual(run._public_bound_sign(row), "negative")
        # На границе компенсации огибающая включает оба знака
        row["gross_bp"]["value"] = -4.0 / 100 * (0.0011 / (1 + 0.8e-7)) * 10000
        self.assertEqual(run._public_bound_sign(row), "UNKNOWN")

    def test_dense_metrics_can_reveal_a_sparse_difference(self):
        x = np.arange(48, dtype=float) / 100
        base = 1 + x * x
        small = np.zeros(48)
        small[[0, 1, 2, 3]] = 0.0001
        disclosure = publication.Disclosure([base], len(x))
        self.assertGreaterEqual(publication.support(base + small), 5)
        self.assertFalse(disclosure.admit(base + small))
        self.assertTrue(disclosure.admit(np.sin(x * 13)))


if __name__ == "__main__":
    unittest.main()
