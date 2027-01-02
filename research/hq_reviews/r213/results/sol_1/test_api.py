"""Авторские проверки основного случая и границ максимальной просадки"""

from decimal import Decimal as D
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r213 import feed
from r213.results.sol_1.api import _continuous_upper, _draw_ranges, _draw_upper, _status, limits


def _round(value):
    return D(value).quantize(D("0.000000001"))


class TestLimits(unittest.TestCase):
    def test_strict_primary_and_flat_change(self):
        cases = {c["id"]: c for c in feed.cases()}
        result = limits(cases["STRICT/H-M"])
        row = result["levels"]["10"]["0"]
        self.assertEqual((row["turn_status"], row["dd_status"]), ("PASS", "PASS"))
        self.assertEqual(
            [_round(row["turnover_added_pp"][side]) for side in ("left", "right")],
            [D("3.578306352"), D("3.578306352")],
        )
        self.assertEqual(
            [_round(row["drawdown_pp"][k]) for k in ("low", "high")],
            [D("0.348461227"), D("1.507597020")],
        )
        full = result["extra"]["10"]["through_100"]
        self.assertEqual((full["turn_status"], full["dd_status"]), ("PASS", "PASS"))
        self.assertEqual(_round(full["drawdown_pp"]["high"]), D("2.292658473"))
        self.assertLess(abs(D(full["turnover_change_pp"]["high"])), D("1e-13"))
        self.assertGreater(D(full["turnover_change_separate_slips_pp"]["high"]), D(".035"))

        flat = limits(cases["FLAT/B-H"])
        self.assertEqual(flat["extra"]["10"]["before"]["turn_status"], "FAIL")
        self.assertEqual(flat["extra"]["10"]["through_100"]["turn_status"], "UNKNOWN")
        self.assertEqual(flat["levels"]["10"]["0"]["dd_status"], "FAIL")

    def test_last_peak_and_equality_with_limit(self):
        old = D(".10")
        loss = D(".10")
        close_left = 1 - (1 - old) * (1 - loss)
        close_right = max(old, loss)
        self.assertEqual((close_left, close_right), (D(".19"), old))
        def upper(d):
            return _draw_upper(d, loss, loss)

        now, added = _draw_ranges((D(0), D(0)), upper, upper)
        self.assertEqual(now, (D(-9), D(9)))
        self.assertEqual(added, now)
        self.assertEqual(now[1], 100 * (close_left - close_right))
        for cap in (D(5), D(25)):
            self.assertEqual(_status((cap, cap), cap), "PASS")
            self.assertEqual(_status((cap, cap + D(".01")), cap), "UNKNOWN")
            self.assertEqual(_status((cap + D(".01"), cap + 1), cap), "FAIL")

    def test_continuous_range_includes_internal_extremum(self):
        gap, left, right = D(".99"), D(1), D(".5")
        fee, limit = D(".005"), D(".01495")
        peak = _continuous_upper(gap, left, right, fee, limit)
        self.assertEqual(peak, D(".99005"))
        for t in (fee, limit):
            self.assertGreater(peak, _draw_upper(gap, left * t, right * t))


if __name__ == "__main__":
    unittest.main()
