from fractions import Fraction as Q
import unittest

from api import feed, measure
from run import issuer_at_common_ends, observe, table


def frozen_case(frozen, k, j, book="H"):
    frozen = tuple(frozen)
    zeros = (0,) * len(frozen)
    c = sum(frozen, Q(0))
    return dict(
        book=book, day="TEST", z=(None,) * len(frozen) + (Q(1, 1000),),
        m=(*zeros, 0), e=Q(0), C=c, frozen=(*frozen, Q(0)), free0=1 - c,
        due=Q(3, 4), past=Q(3, 4),
        plans={"K": dict(status="UNKNOWN", n=(*zeros, k)), "J": dict(status="UNKNOWN", n=(*zeros, j))},
    )


class CompareTests(unittest.TestCase):
    def test_paired_coverage_excludes_empty_and_deduplicates_month(self):
        frozen = (Q(5, 100), Q(4, 100))
        observed = [
            observe(frozen_case(frozen, 1, 0)),
            observe(frozen_case(frozen, 0, 1, "B")),
            observe(frozen_case(frozen, 0, 0, "M")),
        ]
        result = table(observed, feed.PRIMARY)
        self.assertEqual(result["states"], 3)
        self.assertEqual(result["useful_pairs"], dict(
            cells=dict(both=0, only_K=1, only_J=1, neither=1), months_with_any=1,
        ))
        self.assertEqual(result["admitted_pairs"]["cells"]["both"], 3)
        self.assertEqual(result["arms"]["K"]["admitted_empty"], 2)
        self.assertEqual(result["arms"]["J"]["admitted_types"]["BUY"], 1)

    def test_mixed_corner_blocks_both_common_extremes(self):
        row = frozen_case((Q(x, 100) for x in (9, 8, 8, 8, 7)), 1, 1)
        n = row["plans"]["K"]["n"]
        self.assertEqual(row["C"], Q(2, 5))
        self.assertEqual(feed.signed(row, n), (None, None, None, None, None, 1))
        self.assertGreater(issuer_at_common_ends(row, n, feed.PRIMARY), 0)
        mixed = (Q(978, 1000) - feed.F * Q(1, 1000)) / 10 - Q(99, 1000)
        self.assertEqual(feed.scores(row, n, feed.PRIMARY)["issuer"], mixed)
        self.assertLess(mixed, 0)
        self.assertEqual(measure(row, "K", feed.PRIMARY), dict(
            ok=False, active=True, full=False, failures=("issuer",),
        ))
        m = table([observe(row)], feed.PRIMARY)["arms"]["K"]
        self.assertEqual(m["issuer_missed_by_common_ends"], 1)
        self.assertEqual(m["false_active_admissions_by_common_ends"], 1)
        self.assertTrue(measure(row, "K", feed.ZERO)["ok"])
        self.assertFalse(measure(row, "K", feed.ZERO, row["m"])["active"])

    def test_full_execution_and_exact_deadline(self):
        row = dict(
            z=(Q(1, 1000),) * 2, m=(200, 0), e=Q(0), C=Q(0), frozen=(Q(0),) * 2,
            free0=Q(4, 5), due=Q(904, 1000), past=Q(3, 4),
            plans={"K": dict(status="FULL", n=(80, 60))},
        )
        self.assertEqual(measure(row, "K", feed.PRIMARY), dict(
            ok=False, active=True, full=True, failures=("due",),
        ))
        n = (80, 59)
        self.assertTrue(measure(row, "K", feed.PRIMARY, n)["ok"])
        row["due"] += feed.scores(row, n, feed.PRIMARY)["due"]
        self.assertTrue(measure(row, "K", feed.PRIMARY, n)["ok"])
        row["due"] += Q(1, 10**18)
        self.assertEqual(measure(row, "K", feed.PRIMARY, n)["failures"], ("due",))


if __name__ == "__main__":
    unittest.main()
