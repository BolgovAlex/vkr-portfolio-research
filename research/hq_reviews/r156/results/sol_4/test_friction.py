from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r156 import feed
from r156.results.sol_4 import api, run


def window(z, q):
    return dict(z_r=z, q_max=q)


class TransferFeeTests(unittest.TestCase):
    def test_overlap_cut_and_residual(self):
        rows = (
            window(Q(1), Q(1, 10)),
            window(Q(1, 2), Q(1, 2)),
            window(Q(1), Q(1, 4)),
            window(Q(0), Q(9, 10)),
        )
        result = api.friction(rows)
        self.assertEqual(result["0"], dict(cash=0, risk=0, both=0, cut=0, residual=0))
        for bp in ("10", "100"):
            self.assertEqual(result[bp], dict(cash=2, risk=2, both=1, cut=3, residual=0))
        counts, equality = api._summarize(rows, feed)
        self.assertEqual(counts, result)
        self.assertEqual(equality["0"], dict(cash=2, risk=2, both=1))
        self.assertEqual(api._maximum_fee(Q(1), Q(1, 10), feed.LIMIT), 0)

    def test_exact_double_touch_and_one_unit_above(self):
        a = Q(1, 1000)
        z = Q(1000, 1001)
        q = feed.LIMIT / z - a
        self.assertEqual(api._maximum_fee(z, q, feed.LIMIT), a)
        self.assertEqual(api._margins(z, q, a, feed.LIMIT), (0, 0))
        self.assertEqual(api._restore(z, q, a, feed.cap), z)

        above = a + Q(1, 10**30)
        self.assertTrue(all(v < 0 for v in api._margins(z, q, above, feed.LIMIT)))
        cut = api._restore(z, q, above, feed.cap)
        self.assertLess(cut, z)
        self.assertGreaterEqual(min(api._margins(cut, q, above, feed.LIMIT)), 0)
        result, equality = api._summarize((window(z, q),), feed)
        self.assertEqual(result["10"]["cut"], 0)
        self.assertEqual(equality["10"], dict(cash=1, risk=1, both=1))

    def test_two_distinct_caps_and_maximality(self):
        a = Q(1, 1000)
        cash_only = api._restore(Q(1), Q(-1, 5), a, feed.cap)
        risk_only = api._restore(Q(1, 2), Q(1, 2), a, feed.cap)
        self.assertEqual(cash_only, Q(1000, 1001))
        self.assertEqual(risk_only, Q(250, 501))
        self.assertEqual(api._margins(cash_only, Q(-1, 5), a, feed.LIMIT)[0], 0)
        self.assertEqual(api._margins(risk_only, Q(1, 2), a, feed.LIMIT)[1], 0)
        tick = Q(1, 10**20)
        self.assertLess(api._margins(cash_only + tick, Q(-1, 5), a, feed.LIMIT)[0], 0)
        self.assertLess(api._margins(risk_only + tick, Q(1, 2), a, feed.LIMIT)[1], 0)

    def test_zero_transfer_has_no_finite_binding_fee(self):
        z, q, a = Q(0), Q(9, 10), Q(100)
        self.assertIsNone(api._maximum_fee(z, q, feed.LIMIT))
        self.assertEqual(api._margins(z, q, a, feed.LIMIT), (1, Q(1, 4)))
        self.assertEqual(api._restore(z, q, a, feed.cap), 0)

    def test_reject_inexact_or_unsafe_baseline(self):
        for row in (window(0.5, Q(1, 2)), window(Q(1), Q(1, 2))):
            with self.assertRaises(ValueError):
                api.friction((row,))

    def test_public_books_keep_only_prescribed_counts(self):
        rows = tuple(dict(window(Q(1, 2), Q(1, 2)), t=t) for t in range(60, 259))
        result = run.analyze({"H": rows}, feed, api)
        self.assertEqual(result["books"]["H"], api.friction(rows))
        self.assertEqual(set(result["books"]["H"]["100"]), set(api.COUNTS))
        self.assertEqual(result["equalities"]["H"]["0"]["risk"], "TOUCH")
        self.assertEqual(result["book_status"]["H"], "OK")
        self.assertEqual(result["book_status"]["B"], "STOP")
        self.assertIsNone(result["books"]["B"]["0"]["cash"])


if __name__ == "__main__":
    unittest.main()
