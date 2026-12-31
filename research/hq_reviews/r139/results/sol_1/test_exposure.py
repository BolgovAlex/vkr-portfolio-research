from fractions import Fraction as F
import unittest

from api import exposure, feed
from publication import release
from run import measure, mode_counts


class ExposureTest(unittest.TestCase):
    def test_request_alone_blocks_admission(self):
        s = feed.candidate(("0.08", 0), 0, ("0.06", "0.05"), (None, 100))
        value = exposure(s)
        self.assertEqual(value, dict(known_stock=F(1, 20), low=F(1, 20), high=F(13, 100),
                                     requested=F(11, 100), skipped=F(0), only_frozen=True))
        self.assertTrue(all(isinstance(value[k], F) for k in value if k != "only_frozen"))
        self.assertEqual(s["delta"], (0, 50))
        self.assertIsNone(feed.decide(s, "lock"))
        detail = measure(s)
        self.assertEqual(detail["missing_at_high"], F(-1, 50))
        self.assertEqual(detail["high_after"], F(13, 100) / (1 - feed.BUY / 20))
        self.assertEqual(mode_counts(s, detail, "lock")["only_frozen_nonempty_candidate"], 1)

        both = feed.candidate(("0.12", 0), 0, ("0.06", "0.05"), (None, 100))
        self.assertFalse(feed.checks(both)["individual"])
        self.assertFalse(exposure(both)["only_frozen"])

    def test_cash_then_rounding_without_redistributing_missing_target(self):
        s = feed.candidate((0, 0), "0.96", ("0.08", "0.04"), (900, None))
        result = measure(s)
        continuous = F(1, 25) / (1 + feed.BUY)
        self.assertEqual(result["skipped"], F(1, 25))
        self.assertEqual(result["known_stock"], F(9, 250))
        self.assertEqual(result["constraints"], F(2, 25) - continuous)
        self.assertEqual(result["rounding"], continuous - F(9, 250))
        self.assertEqual(result["requested"] - result["low"], F(21, 250))
        self.assertEqual(mode_counts(s, result, "complete")["unknown_prices"], 1)
        for mode in ("skip", "lock"):
            self.assertEqual(mode_counts(s, result, mode)["orders"], 1)

    def test_empty_admission_with_unknown_holding(self):
        s = feed.candidate(("0.05",), 0, ("0.05",), (None,))
        r = measure(s)
        self.assertEqual((r["low"], r["high"]), (0, F(1, 20)))
        self.assertIsNone(feed.decide(s, "skip"))
        self.assertEqual(feed.decide(s, "lock"), (0,))
        self.assertEqual(mode_counts(s, r, "lock")["empty"], 1)


class PublicationTest(unittest.TestCase):
    def test_four_deviations_from_constant_and_prior_result(self):
        groups = ("complete",) * 7 + ("old",) * 5
        prior = tuple(F(i, 100) for i in range(1, 8)) + (F(0),) * 5
        rare = (F(0),) * 7 + (F(1, 100), F(2, 100), F(3, 100), F(4, 100), F(0))
        fixed = tuple(1 - x for x in rare)
        from_prior = tuple(a + b for a, b in zip(prior, rare, strict=True))
        disclosed = release(dict(fixed=fixed, from_prior=from_prior, zero=(F(0),) * 12),
                            groups, known=(prior,))
        self.assertEqual(disclosed, dict(fixed=None, from_prior=None, zero=0))

    def test_residual_recovery_with_three_published_means(self):
        a = (F(1, 10), F(1, 5)) * 6
        b = (F(1, 5), F(1, 10), F(0)) * 4
        rare = (F(1, 100), F(2, 100)) + (F(0),) * 10
        total = tuple(x + y + z for x, y, z in zip(a, b, rare, strict=True))
        result = release(dict(a=a, b=b, total=total), ("complete",) * 12, related=(rare,))
        self.assertEqual(result, dict(a=F(3, 20), b=F(1, 10), total=None))
