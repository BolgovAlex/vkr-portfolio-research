from math import fsum, log, nextafter
import unittest

import numpy as np

from api import REPEATS, SEED, block_indices, estimate
from publication import EPS, disclose
from run import census, criterion, feed, joint


class BootstrapTest(unittest.TestCase):
    def test_calendar_order_wrap_and_last_block_cut(self):
        n, length = 7, 6
        indices = block_indices(n, length)
        starts = np.random.default_rng(SEED).integers(0, n, size=(REPEATS, 2))
        first = np.arange(length)[None, :]
        self.assertEqual(indices.shape, (REPEATS, n))
        np.testing.assert_array_equal(indices[:, :6], (starts[:, :1] + first) % n)
        np.testing.assert_array_equal(indices[:, 6], starts[:, 1])

    def test_repeated_zero_months_stay_in_the_mean(self):
        rows = (dict(g=dict(hist=1.5, equal=1.0)),) + (dict(g=dict(hist=1.0, equal=1.0)),) * 6
        result = estimate(rows, "hist", "equal")
        series = np.array([log(1.5), 0, 0, 0, 0, 0, 0])
        indices = block_indices(7, 6)
        interval = np.quantile(np.mean(series[indices], axis=1), (0.025, 0.975), method="linear")
        self.assertEqual(result["mean"], fsum(series) / 7)
        self.assertEqual((result["low"], result["high"]), tuple(interval))
        equal_rows = (dict(g=dict(hist=0.99, equal=0.99)),) * 7
        self.assertEqual(estimate(equal_rows, "hist", "equal"), dict(mean=0.0, low=0.0, high=0.0))

    def test_point_threshold_and_strictly_positive_lower_endpoint(self):
        high = 2 * feed.DELTA
        self.assertEqual(criterion(feed.DELTA, 0, high), "UNKNOWN")
        self.assertEqual(criterion(feed.DELTA, nextafter(0, 1), high), "PASS")
        self.assertEqual(joint(["PASS", "BELOW_THRESHOLD"]), "BELOW_THRESHOLD")


class CensusTest(unittest.TestCase):
    def test_material_transfer_with_identical_targets(self):
        empty = dict(c=(), groups={k: {"moved": 0.0} for k in ("buy", "sell", "dust_buy", "dust_sell")},
                     goals={a: () for a in feed.ARMS}, g=dict.fromkeys(feed.ARMS, 1.0))
        rows = [dict(empty, ready=i < 205) for i in range(270)]
        trial = dict(empty, ready=True)
        trial["groups"] = dict(empty["groups"], buy={"moved": 0.015625}, sell={"moved": EPS / 2})
        trial["goals"] = dict(empty["goals"], hist=(0.046875, 0.046875),
                              equal=(0.046875, 0.046875))
        rows[0] = trial
        scope, counts = census(rows)
        self.assertEqual((scope["matched"], scope["material"]), (1, 1))
        self.assertEqual(counts["matched"]["distinct"], 0)
        self.assertEqual(counts["matched"]["same_despite_transfer"], 1)


class PublicationTest(unittest.TestCase):
    def test_four_month_residual_and_a_sparse_endpoint(self):
        a = np.array([0.125, 0.0625] * 6)
        b = np.array([0.25, 0.0, 0.125] * 4)
        rare = np.array([1 / 16] * 4 + [0.0] * 8)
        groups = dict(a=(a,), almost=(a + rare,), b=(b,), total=(a + b + rare,),
                      interval=(b, rare), sparse=(rare,))
        self.assertEqual(disclose(groups, [True] * 12), {"a", "b"})
