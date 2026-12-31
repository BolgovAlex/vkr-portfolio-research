from fractions import Fraction as Q
import unittest

from api import compare
from disclosure import EPS, publishable
from run import counts, feed, observe, valid_limits


class CompareTests(unittest.TestCase):
    def test_strict_gain_with_no_cash_requires_outside_retention(self):
        row = feed.prepare(dict(
            book="H", day="s", end="e", ready=True, history=(Q(376, 3), Q(100)),
            c=(Q(9, 100), Q(0)), e=Q(91, 100), x=(Q(9, 100), Q(2, 100)), D=Q(94, 100),
        ))
        full = row["plans"][100]["best"]
        j, k = (row["plans"][0][arm] for arm in ("best", "simple"))
        saving = Q(1007, 4000) * Q(1, 50)
        expected = saving / Q(999, 1000)
        self.assertEqual(full["q"], ((Q(59, 1000) - saving) / Q(999, 1000), Q(1, 50)))
        self.assertEqual(j["buys"], k["buys"])
        self.assertEqual(j["buys"], 0)
        self.assertEqual(compare(row, 0)["gap"], expected)
        self.assertEqual(k["sells"] - j["sells"], expected)
        analysis = observe(row, 0)
        self.assertTrue(analysis["outside"])
        self.assertTrue(analysis["retained"])
        self.assertFalse(analysis["purchased"])
        self.assertFalse(compare(row, 100)["changed"])

    def test_equal_nominal_preserves_composition_information(self):
        row = dict(c=(Q(1, 20),) * 2, e=Q(0), due=Q(0), remaining=Q(3, 4), a=(Q(1, 10),) * 2)
        full = feed.point(row, (Q(1, 20), Q(1, 25)), 100)
        j = feed.point(row, (Q(1, 25), Q(1, 20)), 0)
        k = feed.trim(row, full, 0)
        row["plans"] = {0: dict(best=j, simple=k, winner="ray", ray=k), 100: dict(best=full)}
        result = counts([observe(row, 0), None])
        self.assertEqual(result["same_nominal_different_positions"], 1)
        self.assertEqual(result["outside_equal_nominal"], 1)
        self.assertEqual(result["strict_gain"], 0)
        self.assertEqual(result["stop"], 1)
        self.assertEqual(result["decomposition"], "UNKNOWN")

    def test_stop_and_limit_exactness(self):
        self.assertIsNone(compare({"plans": {0: None, 100: None}}, 0))
        with self.assertRaises(ValueError):
            compare({}, False)
        q = (Q(1, 10) - EPS,)
        plan = dict(q=q, stock=q[0], high=q[0], cost=10 * EPS)
        self.assertTrue(valid_limits(plan, (Q(1, 10),)))
        self.assertFalse(valid_limits(dict(plan, cost=11 * EPS), (Q(1, 10),)))

    def test_recovered_sparse_residual_suppresses_mean(self):
        one = (Q(1),) * 32
        sparse = tuple(EPS if i % 2 else Q(0) for i in range(len(one)))
        gap = tuple(Q(i, 100) for i in range(len(one)))
        self.assertFalse(publishable(gap, sparse, [one]))
        spikes = tuple(Q(1) if i in (0, 5, 12, 31) else Q(0) for i in range(len(one)))
        related = tuple(2 * a + b for a, b in zip(gap, spikes, strict=True))
        self.assertFalse(publishable(gap, (Q(0),) * len(one), [one, related]))
        self.assertTrue(publishable(gap, (Q(0),) * len(one), [one]))


if __name__ == "__main__":
    unittest.main()
