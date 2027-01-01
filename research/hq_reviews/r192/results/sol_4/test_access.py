"""Авторские проверки общего закона, пустого знаменателя и денежной границы"""

from decimal import Decimal as D
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r192 import feed
from r192.results.sol_4.api import _mean_cell_rate, _vectors, access, study


def cells_for_counts(by_access):
    rows = []
    for i, label in feed.KEYS:
        submitted, blocked = by_access[label]
        row = dict(nav=D(100_000), submitted=submitted, blocked=blocked,
                   filled=submitted - blocked, outside=0)
        rows.append(dict(regime=i, access=label, **{b: dict(row) for b in feed.BOOKS}))
    return rows


class AccessTests(unittest.TestCase):
    def test_ratio_of_means_weights_submissions_and_uses_first_tie(self):
        rows = cells_for_counts({
            label: (100, 0) if label == "published" else (10, 5) for label in feed.ACCESS
        })
        benchmarks = feed.benchmarks()
        result = access(rows, list(benchmarks.values()), benchmarks)
        rate = result["H"]["blocked_rate"]
        self.assertEqual(result["status"], "PASS")
        self.assertEqual((rate["low_id"], rate["high_id"]), (0, 0))
        self.assertEqual(D(rate["low"]).quantize(D("0.000000000001")), D("0.045454545455"))
        self.assertEqual(_mean_cell_rate(_vectors(rows, "H"), benchmarks["series"]), Fraction(1, 4))

    def test_zero_denominator_is_unknown_and_omitted_from_ratio_extrema(self):
        rows = cells_for_counts({
            label: (10, 5) if label.startswith("separated") else (0, 0) for label in feed.ACCESS
        })
        benchmarks = feed.benchmarks()
        result = access(rows, list(benchmarks.values()), benchmarks)
        rate = result["H"]["blocked_rate"]
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual((rate["low_id"], rate["high_id"]), (1, 1))
        self.assertIsNone(rate["series"])
        self.assertEqual((D(rate["low"]), D(rate["high"])), (D("0.5"), D("0.5")))
        self.assertEqual(D(result["H"]["blocked"]["low"]), 0)

    def test_bad_common_weights_stop(self):
        rows = cells_for_counts(dict.fromkeys(feed.ACCESS, (10, 0)))
        benchmarks = feed.benchmarks()
        bad = list(benchmarks["series"])
        bad[0] += Fraction(1, 9)
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            access(rows, [tuple(bad)], benchmarks)

    def test_published_bounds_and_family_pairing(self):
        result = study()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(len(result["matched_vertices"]), 18)
        penalty = result["B"]["penalty_usd"]
        self.assertEqual((penalty["low_id"], penalty["high_id"]), (3, 31))
        self.assertEqual(D(penalty["low"]).quantize(D("0.01")), D("-1316.86"))
        self.assertEqual(D(penalty["high"]).quantize(D("0.01")), D("1381.45"))
        for book in feed.BOOKS:
            by_metric = result["series_minus_separated"][book]
            with self.subTest(book=book):
                self.assertEqual(by_metric["blocked_rate"]["matched_sign"]["sign"], "POSITIVE")
                self.assertGreater(D(by_metric["blocked"]["matched"]["low"]), 0)
                lo, hi = (D(by_metric["penalty_usd"]["matched"][key]) for key in ("low", "high"))
                self.assertLess(lo, 0)
                self.assertGreater(hi, 0)
                self.assertEqual(by_metric["blocked_rate"]["free_can_reverse_independent"], book == "H")


if __name__ == "__main__":
    unittest.main()
