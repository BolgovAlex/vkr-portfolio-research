from math import log1p
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r152 import feed
from r152.results.sol_4 import api, publication, run


def month():
    row = dict(
        c=(0.0,) * 8,
        e=0.0,
        w=dict(E=(0.1,) * 8, HALF=(0.05,) * 8),
        ready=True,
        stats={
            "E": {"H": dict(mu=0.006, v=0.0026), "B": dict(mu=100.0, v=0.0029)},
            "HALF": {"H": dict(mu=0.003, v=0.0001), "B": dict(mu=-100.0, v=0.0001)},
        },
    )
    row["points"], row["choice"] = feed.action(row)
    row["y"] = {"E": 0.02, "HALF": 0.01}
    return row


class FrictionTests(unittest.TestCase):
    def test_fee_changes_choice_and_fixed_result_is_separate(self):
        row = month()
        self.assertEqual(row["choice"], {"H": "E", "B": "HALF"})
        base = api.friction((row,), 10, 0)
        free = api.friction((row,), 0, 0)
        expected = log1p(0.01) - log1p(0.02)
        self.assertEqual(base["switches"], 1)
        self.assertAlmostEqual(base["mean"], expected + log1p(0.0008) - log1p(0.0004), places=14)
        self.assertEqual(base["mean"], base["fixed"])
        self.assertEqual(free["switches"], 0)
        self.assertEqual(free["mean"], 0.0)
        self.assertEqual(free["fixed"], expected)

    def test_signal_fields_only_and_exact_choice_boundary(self):
        row = month()
        for key in feed.SIZES:
            row["stats"][key]["H"]["mu"] = 0.0
            row["stats"][key]["H"]["v"] = 0.001
            row["stats"][key]["B"]["v"] = 0.001
        row["stats"]["HALF"]["H"]["v"] += feed.EPS / 2
        row["stats"]["HALF"]["B"]["v"] += feed.EPS * 2
        row["points"], row["choice"] = feed.action(row)
        action = feed.action

        def signal_only(signal, fee, slip):
            self.assertEqual(set(signal), {"c", "e", "w", "stats", "ready"})
            return action(signal, fee, slip)

        with patch.object(feed, "action", side_effect=signal_only):
            at_zero = api.friction((row,), 0, 0)
        self.assertEqual(at_zero["switches"], 1)
        self.assertEqual(at_zero["mean"], log1p(0.02) - log1p(0.01))

    def test_commission_is_charged_at_execution_price(self):
        p = feed.point((0.2,), 0.0, (0.0,), 10, 100)
        self.assertAlmostEqual(p["commission"], 0.2 * 0.99 * 0.001)
        self.assertAlmostEqual(p["A"], 1 - 0.2 * (1 - 0.99 * 0.999))

    def test_cash_month_in_denominator(self):
        row = month()
        quiet = dict(row, ready=False, w=dict(E=(0.0,) * 8, HALF=(0.0,) * 8), y=dict(E=0.0, HALF=0.0))
        quiet["points"], quiet["choice"] = feed.action(quiet)
        result = api.friction((row, quiet), 10, 0)
        self.assertEqual(result["mean"], api.friction((row,), 10, 0)["mean"] / 2)
        self.assertEqual(result["switches"], 1)


class PublicationTests(unittest.TestCase):
    def test_dense_values_can_reveal_a_four_month_remainder(self):
        x = np.arange(48, dtype=float) / 100
        base = x * x
        sibling = x**3
        sparse = np.zeros(48)
        sparse[[0, 1, 2, 3]] = 0.001
        target = 1 + 2 * base - sibling + sparse
        guard = publication.Disclosure((base, sibling), len(x))
        self.assertGreaterEqual(publication.support(target), 5)
        self.assertFalse(guard.admit((target,)))
        safe = np.sin(x * 13)
        self.assertTrue(guard.admit((safe,)))
        self.assertFalse(guard.admit((safe + sparse,)))

    def test_percentile_vectors_match_shared_interval(self):
        x = np.asarray([i / 10**5 if i % 4 else 0.0 for i in range(270)])
        info = feed.interval(x)
        edges = publication.percentile_vectors(x, feed.block_indices(len(x), 6), info)
        self.assertAlmostEqual(np.mean(edges[0]), info["low"])
        self.assertAlmostEqual(np.mean(edges[1]), info["high"])
        self.assertEqual(run._conclusion(dict(mean=0.0, low=-feed.DELTA, high=0), feed.DELTA), "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
