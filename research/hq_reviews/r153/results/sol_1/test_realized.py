from math import fsum
import unittest
from unittest.mock import patch

import numpy as np

from api import feed, panel, realized, variance_terms
from disclosure import safe_group
from r152 import feed as bootstrap
from run import decomposed, deletion_counts


def observation(v, e, ready=True):
    return dict(ready=ready, y={"V": v, "E": e})


class RealizedTests(unittest.TestCase):
    def test_paired_interval_recenters_each_draw_and_excludes_cash(self):
        rows = (
            observation(0.0, 0.0), observation(0.0, 0.0),
            observation(0.2, 0.0), observation(0.2, 0.0),
            observation(0.0, 0.0, False), observation(0.0, 0.0, False),
        )
        draws = np.array([[0, 1, 4, 0, 1, 4], [2, 3, 5, 2, 3, 5]])
        with (
            patch.object(bootstrap, "DAYS", tuple(range(7))),
            patch.object(bootstrap, "block_indices", return_value=draws),
            patch.object(feed, "block_indices", return_value=draws),
        ):
            result = realized(rows)
        loss = feed.loss(0.2)
        self.assertEqual(result["n"], 4)
        self.assertAlmostEqual(result["mean"], loss / 2)
        self.assertAlmostEqual(result["low"], 0.025 * loss)
        self.assertAlmostEqual(result["high"], 0.975 * loss)
        self.assertAlmostEqual(result["variance"], 0.01)
        self.assertEqual((result["var_low"], result["var_high"]), (0.0, 0.0))

    def test_decomposition_uses_population_variance(self):
        rows = (observation(0.2, 0.1), observation(0.0, -0.1))
        use, y, l = panel(rows)
        delta = l[:, 0] - l[:, 1]
        result = decomposed(use, y, delta, variance_terms(y, use))
        self.assertAlmostEqual(fsum(result["half_variance"]) / 2, 0.0)
        self.assertAlmostEqual(fsum(result["half_squared_mean"]) / 2, 0.005)
        self.assertAlmostEqual(fsum(fsum(v) for v in result.values()), fsum(delta))

    def test_deletion_counts_over_calendar_without_wrapping(self):
        use, y, l = panel((observation(0.4, 0.0), observation(0.0, 0.0, False),
                           observation(0.0, 0.15), observation(0.0, 0.15)))
        results = deletion_counts(use, y, l[:, 0] - l[:, 1], block=2)
        for r in results.values():
            self.assertEqual(r["tested"], 3)
            self.assertEqual(r["loss_flips"], 1)
            self.assertEqual(r["undefined"], 0)

    def test_recoverable_four_month_residual_blocks_release(self):
        baseline = np.arange(32) / 32
        spikes = np.zeros(32)
        spikes[[0, 5, 12, 31]] = 1
        self.assertFalse(safe_group([baseline], [2 * baseline + spikes]))
        self.assertTrue(safe_group([baseline], [np.ones(32)]))


if __name__ == "__main__":
    unittest.main()
